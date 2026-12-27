"""Which actions need the user's review before they run.

The model flags what it knows to be sensitive. These rules catch the rest, from what is known about the screen: the
app in front, the field that has the keyboard, and the words around a button. Asking too often teaches people to
press Allow without reading, so what is harmless or easy to undo is left alone: Enter in a search field, a new line
in an editor, closing a tab.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from skyhop import apps_seen
from skyhop.actions import normalize_keys
from skyhop.apps_seen import Place

ACTION_TOOLS = {"press", "click", "double_click", "right_click", "drag", "type_text", "press_keys", "scroll", "open"}
AIMED = {"press", "click", "double_click"}

_RISKY_COMBOS = [
    {"shift", "delete"},
    {"alt", "f4"},
    {"ctrl", "f4"},
    {"ctrl", "q"},
    {"command", "q"},
    {"command", "backspace"},
    {"command", "delete"},
    {"ctrl", "shift", "delete"},
]

_RISKY_OPEN = re.compile(r"\.(?:exe|msi|msix|appx|bat|cmd|ps1|psm1|sh|bash|zsh|command|tool|app|scr|vbs|vbe|js|jse|wsf|wsh|hta|lnk|url|pif|com|cpl"
                         r"|reg|inf|jar|py|pyw|pl|rb|pkg|mpkg|dmg|iso|scpt|scptd|applescript|workflow|terminal|desktop|appimage|deb|rpm|run"
                         r"|flatpakref|mobileconfig|crx|xpi)$", re.I)

_DOWNLOADS = re.compile(r"\.(?:exe|msi|msix|bat|cmd|ps1|scr|pkg|dmg|appimage|deb|rpm|apk)$", re.I)

# A command that deletes, overwrites, gets more rights or runs something fetched from the web.
_COMMAND = re.compile(
    r"(?:^|[\n;&|(`]|\$\()\s*(?:sudo|doas|su|runas|pkexec|rmdir|rd|del|erase|dd|mkfs\S*|fdisk|parted|diskpart|shutdown"
    r"|reboot|halt|poweroff|killall|pkill|taskkill|crontab|launchctl|systemctl|bcdedit|vssadmin|reg\s+(?:add|delete|import)|net\s+user"
    r"|invoke-expression|iex|remove-item|clear-content|format-volume|set-executionpolicy|history\s+-c)\b"
    r"|(?:^|[\n;&|])\s*format(?:\.com)?\s+[a-z]:|\brm\s+-\w*[rf]|\brm\s+--(?:recursive|force)|\b(?:chmod|chown)\s+-R\b|\bdiskutil\s+(?:erase|partition|apfs\s+delete)"
    r"|\bgit\s+(?:push\s+.*(?:--force|-f\b)|reset\s+--hard|clean\s+-\w*f)|\bfind\b.*-(?:delete|exec)\b"
    r"|\b(?:curl|wget|iwr|invoke-webrequest)\b.*\|\s*(?:sudo\s+)?(?:\w*sh|python\d?|perl|ruby|iex)\b|\bpowershell\S*\s.*-e(?:nc|ncodedcommand)?\b"
    r"|\b(?:drop|truncate)\s+(?:table|database|schema)\b|\bdelete\s+from\s+\w|>\s*/dev/(?:sd|disk|nvme)|\bosascript\s+-e", re.I)
# Commands that only look; anything with a pipe, a redirect or a second command in it is not one of these.
_LOOKS = re.compile(r"^\s*(?:ls|dir|pwd|cd|cat|head|tail|less|more|wc|whoami|hostname|date|uptime|clear|cls|which|where|man|help|tree|stat|file|du|df|ps"
                    r"|git\s+(?:status|log|diff|show|branch)|(?:python3?|node|npm|git|uv|cargo)\s+--version)(?:\s[^;&|<>`$\n]*)?$", re.I)

# A control with one of these words in its name sends, pays, deletes or is otherwise hard to undo.
_RISKY_CONTROL = re.compile(r"\b(?:send|delete|remove|erase|discard|pay|buy|purchase|order|checkout|submit|post|publish|"
                            r"transfer|uninstall|reset|sign out|log out|shut down|restart|power off|without saving|"
                            r"don[’']t save|(?:move to|empty) (?:the )?(?:trash|(?:recycle )?bin)"
                            # French, German, Spanish and Portuguese, Italian, Dutch, Polish, Turkish
                            r"|envoyer|supprimer|effacer|payer|acheter|commander|publier|désinstaller"
                            r"|senden|absenden|löschen|entfernen|bezahlen|kaufen|bestellen|veröffentlichen|deinstallieren"
                            r"|enviar|eliminar|borrar|excluir|apagar|pagar|comprar|publicar|desinstalar"
                            r"|invia|elimina|cancella|paga|acquista|pubblica|disinstalla"
                            r"|verzenden|versturen|verwijderen|betalen|kopen|bestellen|wyślij|usuń|zapłać|kup teraz"
                            r"|gönder|sil|öde|satın al"
                            r"|отправить|удалить|оплатить|купить|опубликовать|भेजें|हटाएं|हटाएँ|मिटाएं|भुगतान करें|खरीदें)(?!\w)"
                            r"|发送|删除|付款|支付|购买|发布|卸载|送信|削除|支払|購入|公開|보내기|전송|삭제|결제|구매|إرسال|حذف|ادفع|شراء|نشر", re.I)

# These say yes to whatever the dialog around them asks.
_AGREES = re.compile(r"\W*(?:ok(?:ay)?|yes|continue|confirm|allow|always allow|agree|i agree|accept|accept all|proceed|apply|"
                     r"finish|done|next|replace|overwrite|grant|install|update|oui|ja|sí|sim|да|हाँ|是|はい|예)\W*", re.I)
_LETS = re.compile(r"\W*(?:allow|always allow|allow (?:once|full access|while using.*)|grant|grant access|install|i agree|agree)\W*", re.I)
_COOKIES = re.compile(r"\bcookies?\b", re.I)
# What a dialog says when its OK button does harm.
_WARNS = re.compile(r"\b(?:delet(?:e|ed|ing)|remov(?:e|ed|ing)|eras(?:e|ed|ing)|discard|unsaved|permanent(?:ly)?|overwrit\w+|already exists|"
                    r"replace (?:it|the (?:existing )?(?:file|item))|uninstall\w*|lose|lost|undone|irreversible|pay(?:ment)?|purchase|charged?|"
                    r"subscri(?:be|ption)|shut down|restart|log out|sign out|send(?:ing)? (?:it|this|the)|"
                    r"supprim\w+|lösch\w+|gelöscht|elimin\w+|borrar\w*|exclu\w+|cancellar\w+|verwijder\w+|удал\w+)\b|删除|削除|삭제|حذف", re.I)
NEAR_ITEMS = 8  # texts and controls before a button that can belong to the same dialog
SMALL_PAGE = 25  # a window with no more than this is a dialog, all of it

_SEARCHES = re.compile(r"search|\bfind\b|address|\burl\b|location|filter|go to|omnibox|query|look up|jump to|spotlight|save as|file ?name|folder|rename"
                       r"|recherch|such|buscar|pesquisar|cerca|zoek|szukaj|\bara\b|поиск|खोज|搜索|検索|검색|بحث", re.I)
_MESSAGES = re.compile(r"message|repl(?:y|ies)|comment|\bchat\b|\bask\b|\bpost\b|compose|prompt|nachricht|mensaje|mensagem|messaggio|bericht|сообщ|संदेश|消息|メッセージ|메시지|رسالة"
                       r"|antwort|répond|respond|commentaire", re.I)
_BODY = re.compile(r"\bbody\b|document|editor|notes?\b", re.I)
_A_BODY = re.compile(r"\b(?:message|e-?mail|comment|reply) body\b", re.I)
# A browser's address bar, or a box that asks an AI or searches.
_ADDRESS = re.compile(r"\btype (?:a |an )?(?:url|web address)\b|omnibox|\baddress (?:bar|and search)\b|^\W*ask\b.*\bor (?:search|type|find)\b", re.I)
# "Search in messages" where the verb comes last.
_SEARCHES_MESSAGES = re.compile(r"\b(?:nachrichten|chats|kommentare) (?:durch)?suchen\b|メッセージ[をの]?検索|메시지 ?검색|संदेश\S* खोज", re.I)
_PAYS = re.compile(r"card number|credit card|debit card|\bcvv\b|\bcvc\b|security code|expir(?:y|ation)|\biban\b|account number|routing number|sort code|\bupi\b"
                   r"|one.?time (?:code|password)|\botp\b|verification code|\bpin\b|passcode|password|passwort|mot de passe|contraseña|senha|पासवर्ड|密码|パスワード", re.I)

SENDS = "This may send what was typed"
SUBMITS = "This may submit the form"
RUNS = "This runs the command"
PRESSES = "This presses the selected button"
SECRET = "This types into a password or payment field"


def agrees(name: str) -> bool:
    return bool(_AGREES.fullmatch(name))


def risky_control(control: str) -> bool:
    return bool(_RISKY_CONTROL.search(control))


def _name(control: str | None) -> str:
    named = re.search(r'"(.+)"$', control or "")
    return named[1] if named else ""


TYPED_IN = ("field", "area", "combobox", "document")
# What holds other things. Its name is a title, and Enter does not press it.
_HOLDERS = ("window", "webarea", "scrollarea", "table", "outline", "list", "browser")


def _on_control(where: Place) -> bool:
    """Whether a button or the like has the keyboard, so that Enter or Space presses it."""
    return bool(where.role) and where.role not in TYPED_IN and where.role not in _HOLDERS


def _pressed(called: str, control: str, near: str) -> str | None:
    """Why pressing this control needs a review; "" when its name says so, None when it does not."""
    if risky_control(control):
        return ""
    if _LETS.fullmatch(called) and not _COOKIES.search(near):
        return "This gives a permission or installs something"
    if agrees(called) and _WARNS.search(near):
        return "Read what the window says first"
    return None


def _by_key(where: Place, near: str) -> str:
    """Why Enter or Space on the selected control needs a review, or ""."""
    if not _on_control(where) or apps_seen.FILES.search(where.app) and where.role in ("row", "cell", "image", "other"):
        return ""  # a file can be called anything
    why = _pressed(where.name, where.name, near)
    return "" if why is None else why or f"{PRESSES}, “{where.name[:60]}”"


def _searches(where: Place) -> bool:
    """Whether the field looks things up. A chat, or the person in it, can be called "search" or "folder" too, so in
    a field for messages only a word that comes before "message" counts, and in a chat app only the first one."""
    found, message = _SEARCHES.search(where.name), _MESSAGES.search(where.name)
    if apps_seen.CHATS.search(where.app):
        first = _SEARCHES.match(where.name.lstrip())
        return bool(first) and where.name.lstrip()[first.end():][:1] not in ("-", "_") or bool(_SEARCHES_MESSAGES.search(where.name))
    if _ADDRESS.search(where.name) or _SEARCHES_MESSAGES.search(where.name):
        return True
    return bool(found) and (message is None or found.start() < message.start())


def _for_messages(name: str) -> bool:
    """Whether Enter sends from a field with this name. In the body of a mail it starts a new line."""
    message, body = _MESSAGES.search(name), _BODY.search(name)
    return bool(message) and not _A_BODY.search(name) and (body is None or message.start() < body.start())


def _enter(where: Place, near: str, typed: str) -> str:
    """Why Enter needs a review here, or ""."""
    if why := _by_key(where, near):
        return why
    if apps_seen.TERMINALS.search(where.app):
        return "" if _LOOKS.match(typed) else RUNS
    if where.role in TYPED_IN or not where.role and where.app and typed:
        if _searches(where) or apps_seen.EDITORS.search(where.app) or apps_seen.FILES.search(where.app):
            return ""
        if _for_messages(where.name):
            return SENDS
        if apps_seen.CHATS.search(where.app):
            return SENDS
        if where.role == "area":  # a new line, unless nothing says what the field is for
            return "" if where.name or apps_seen.MAIL.search(where.app) else SENDS
        if where.role == "field":
            return SUBMITS
        return SENDS if not where.role else ""
    return "This says yes to the window in front" if (where.role or where.app) and _WARNS.search(near) else ""


def _plain(key: str) -> str:
    """A key by its everyday name: the left and right Shift are both Shift, and the number pad has an Enter too."""
    return "enter" if re.fullmatch(r"(?:kp|num|numpad)_?enter", key) else re.sub(r"^(shift|ctrl|control|alt|option|win|command|super)_?(?:left|right|[lr])$", r"\1", key)


def _keys(keys: set[str], where: Place, near: str, typed: str) -> str:
    keys = set(normalize_keys([_plain(k) for k in keys]))
    if any(combo <= keys for combo in _RISKY_COMBOS):
        return "This closes the app or deletes something"
    if "enter" in keys:
        if keys & {"ctrl", "command"}:
            return SENDS
        return _enter(where, near, typed) if keys <= {"enter"} else _by_key(where, near) if keys <= {"enter", "shift"} else ""
    if keys in ({"space"}, {"space", "shift"}):
        return _by_key(where, near)
    if keys == {"command", "shift", "d"} and apps_seen.MAIL.search(where.app) or keys == {"alt", "s"} and "outlook" in where.app:
        return SENDS
    if keys == {"delete"} and where.role and where.role not in TYPED_IN:
        return "" if apps_seen.EDITORS.search(where.app) else "This may delete what is selected"
    return ""


def review(name: str, args: dict, confirm_all: bool = False, control: str | None = None, where: Place = Place(), near: str = "",
           typed: str = "", prompt: bool = False) -> str | None:
    """Why the user should see this action before it runs; "" when that is plain from the action; None when it can just run.

    `control` names the listed control the action is on, such as 'button "Send"'; `where` is what has the keyboard;
    `near` is the text around the control, or of the dialog in front; `typed` is what was typed there just before;
    `prompt` says that the system itself asks for a permission or a password at that point.
    """
    if name not in ACTION_TOOLS:
        return None
    if confirm_all or args.get("sensitive"):
        return ""
    if name != "scroll" and (prompt or name in ("type_text", "press_keys") and apps_seen.PROMPTS.search(where.app)):
        return "The system asks for your permission here"
    if name in AIMED and control:
        why = _pressed(_name(control), control, near)
        if why is not None:
            return why
    if name == "press_keys":
        return _keys(set(normalize_keys(list(args.get("keys", [])))), where, near, typed) or None
    if name == "open":
        target = str(args.get("target", "")).strip().rstrip(". ")
        if target.startswith(("\\\\", "//")):
            return "This connects to another computer"
        address = urlparse(target)
        if address.scheme.lower() in ("http", "https"):  # a page; the ending of its site's name says nothing
            return "This downloads a program" if _DOWNLOADS.search(address.path) else None
        return "This runs a program" if _RISKY_OPEN.search(target) else None
    if name == "type_text":
        text, field = str(args.get("text", "")), _name(control) or where.name
        if where.secret and not control or _PAYS.search(field):
            return SECRET
        if _COMMAND.search(text):
            return "This command can delete or change a lot"
        if not control and re.search(r"\s", text) and (why := _by_key(where, near)):  # a space presses it too
            return why
        if re.search(r"[\r\n]", text):
            into = Place(where.app, control.split(" ")[0], field) if control else where
            before, last = re.split(r"[\r\n]", text.rstrip("\r\n"))[0], text
            return _enter(into, near, before or last) or None
    return None


def needs_review(name: str, args: dict, confirm_all: bool = False, control: str | None = None, **known) -> bool:
    return review(name, args, confirm_all, control, **known) is not None


def is_step(name: str) -> bool:
    """Something done, or shown, that History keeps; waiting and looking are not."""
    return name in ACTION_TOOLS or name == "point"


def step(name: str, args: dict, control: str | None = None) -> str:
    """The action as a short line for the list of steps, which is kept: never the words typed, nor a full address."""
    named = re.search(r'"(.+)"$', control or "")
    on = f" “{named[1]}”" if named else ""
    if name == "type_text":
        return f"Type in{on}" if on else "Type"
    if name == "open":
        target = str(args.get("target", ""))
        return f"Open {urlparse(target).hostname or target}"[:80]
    if name == "point":
        return f"Point at {args.get('label') or 'something'}"
    reason = " ".join(str(args.get("reason") or "").split()).rstrip(".")
    if reason and not on:
        return (reason[0].upper() + reason[1:])[:80]
    return describe(name, {**args, "reason": None}, on.strip() or None)[:80]


def describe(name: str, args: dict, control: str | None = None, hide: bool = False) -> str:
    """The action in plain words, for the status line and for the question before a sensitive one.
    `hide`: what is typed is a secret."""
    text = str(args.get("text", ""))
    text = f"{len(text)} hidden characters" if hide else text
    keys = " + ".join(str(k).capitalize() for k in args.get("keys", []) or [])
    on = f" {control}" if control else ""
    words = {
        "press": f"Press{on or ' a control'}", "click": f"Click{on}", "double_click": f"Double-click{on}",
        "right_click": f"Right-click{on}", "drag": "Drag", "scroll": "Scroll",
        "type_text": f"Type “{text}”" + (f" in{on}" if on else ""), "press_keys": f"Press {keys}",
        "open": f"Open {args.get('target', '')}", "wait": "Waiting", "screenshot": "Looking at the screen",
        "point": f"Point at {args.get('label') or 'something'}", "annotate": "Draw on the screen",
        "say": "Show a note", "clear_annotations": "Clear the drawings",
    }.get(name, name.replace("_", " ").capitalize())
    reason = args.get("reason")
    return f"{words}: {reason}" if reason else words
