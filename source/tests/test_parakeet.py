import hashlib
import io

import pytest

from skyhop import parakeet


@pytest.fixture
def files(monkeypatch, tmp_path):
    """Two small stand-in model files, served by a fake opener."""
    served = {"a.json": b"{}", "b.onnx": b"weights"}
    monkeypatch.setenv("SKYHOP_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(parakeet, "FILES", {n: (len(d), hashlib.sha256(d).hexdigest()) for n, d in served.items()})
    return served


def opener(served, asked=None):
    def open_(url):
        name = url.rsplit("/", 1)[1]
        if asked is not None:
            asked.append(name)
        return io.BytesIO(served[name])
    return open_


def test_install_fetches_the_pinned_files_once(files):
    asked = []
    assert not parakeet.installed()
    parakeet.install(opener(files, asked))
    assert parakeet.installed()
    parakeet.install(opener(files, asked))
    assert asked == ["a.json", "b.onnx"]  # nothing fetched the second time


def test_the_pinned_files_are_the_ones_this_onnx_asr_release_loads():
    # A stale pin once made the first download 404 for every user: keep the names that
    # onnx-asr's "nemo-conformer-tdt" layout resolves, so a rename here fails a test.
    assert set(parakeet.FILES) == {"config.json", "vocab.txt", "decoder_joint-model.int8.onnx",
                                   "encoder-model.int8.onnx"}
    assert parakeet.FILES["config.json"][0] == 221  # the v3 export's own config, not a placeholder


def test_the_revision_is_a_full_commit_sha():
    assert len(parakeet.REVISION) == 40 and all(c in "0123456789abcdef" for c in parakeet.REVISION)


def test_a_file_that_fails_its_checksum_is_never_kept(files):
    tampered = {**files, "b.onnx": b"tampered"}
    with pytest.raises(RuntimeError, match="checksum"):
        parakeet.install(opener(tampered))
    assert not parakeet.installed()
    assert not list(parakeet.folder().glob("*.part"))


class Reply(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200):
        super().__init__(data)
        self.status = status


def test_a_dropped_download_carries_on_where_it_stopped(files):
    weights, asked, seen = files["b.onnx"], [], []

    def flaky(request):
        if isinstance(request, str):
            asked.append("whole")
            return Reply(files["a.json"]) if request.endswith("a.json") else Reply(weights[:3])  # then it drops
        asked.append(request.get_header("Range"))
        return Reply(weights[3:], 206)

    parakeet.install(flaky, on_bytes=lambda done, total: seen.append((done, total)), sleep=lambda s: None)
    assert parakeet.installed()
    assert asked == ["whole", "whole", "bytes=3-"]
    assert seen[-1] == (len(weights) + 2, len(weights) + 2) and seen == sorted(seen)


def test_a_server_that_starts_over_does_not_spoil_the_file(files):
    parakeet.folder().mkdir(parents=True)
    (parakeet.folder() / "b.onnx.part").write_bytes(b"wei")
    parakeet.install(lambda request: Reply(files["a.json" if isinstance(request, str) else "b.onnx"]), sleep=lambda s: None)
    assert parakeet.installed()


def test_what_came_is_kept_when_the_connection_never_returns(files):
    def dead(request):
        if isinstance(request, str) and request.endswith("a.json"):
            return Reply(files["a.json"])
        if isinstance(request, str):
            return Reply(files["b.onnx"][:4])
        raise OSError("no route")

    with pytest.raises(OSError, match="no route"):
        parakeet.install(dead, sleep=lambda s: None)
    assert (parakeet.folder() / "b.onnx.part").read_bytes() == files["b.onnx"][:4]


def test_a_full_drive_is_said_before_downloading(files, monkeypatch):
    monkeypatch.setattr(parakeet.shutil, "disk_usage", lambda path: type("Usage", (), {"free": 10_000_000})())
    with pytest.raises(RuntimeError, match="MB free"):
        parakeet.install(opener(files))


@pytest.mark.parametrize("languages, left_out", [
    ("en-IN", ("CYRILLIC", "GREEK")), ("en-US,ru-RU", ("GREEK",)), ("el_GR", ("CYRILLIC",)), ("", ())])
def test_alphabets_no_language_of_this_computer_uses_are_left_out(languages, left_out):
    assert parakeet.unused_alphabets(languages) == left_out


def test_english_is_not_spelled_in_russian_letters():
    np = pytest.importorskip("numpy")

    class Model:
        _vocab = {0: " Опен", 1: " Open", 2: "é", 3: "<blk>", 4: "."}

        def _decode(self, tokens, state, encoded):
            return np.array([0.9, 0.8, 0.1, 0.2, 0.3], dtype=np.float32), 1, state

    model = Model()
    parakeet.leave_out(model, ("CYRILLIC", "GREEK"))
    scores, step, state = model._decode([], "state", None)
    assert model._vocab[int(scores.argmax())] == " Open" and (step, state) == (1, "state")
    assert np.isfinite(scores[1:]).all()  # other letters, marks and the blank stay
