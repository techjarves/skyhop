

def test_who_used_skyhop_before_the_question_is_not_stopped_by_it(tmp_path):
    from skyhop.config import load_config

    file = tmp_path / "config.json"
    for saved, allowed in (('{"onboarded": true}', True), ('{"onboarded": false}', False), ('{"onboarded": true, "access": false}', False)):
        file.write_text(saved, encoding="utf-8")
        assert load_config(file).access is allowed
