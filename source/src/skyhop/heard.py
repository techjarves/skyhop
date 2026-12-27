"""What a sentence from the microphone is: something for Skyhop to do, an answer to its question, or talk in the room.

The microphone also hears people talking, and the video Skyhop just opened, so without "Hey Sky" a sentence counts only
when it sounds like an order or a question to a computer. The rules know English. They can't be right every time:
"open the door" is an order too.
"""

from __future__ import annotations

import os
import re

from skyhop.commands import parse

MAX_ORDER = 25  # words
MAX_QUESTION = 12
MAX_REPLY = 8

THING = r"(?:videos?|results?|links?|ones?|tabs?|songs?|items?|pages?|options?|buttons?|pictures?|images?|files?|rows?|lines?)"
VERBS = (r"open|close|scroll|play|pause|resume|stop|click|double click|right click|press|tap|hit|select|choose|pick|search|find|"
         r"look|go|type|write|enter|show|make|turn|switch|move|drag|copy|paste|cut|undo|redo|delete|remove|send|read|tell|take|set|"
         r"add|create|start|skip|zoom|save|download|reply|summari[sz]e|explain|translate|check|change|rename|refresh|reload|"
         r"mute|unmute|increase|decrease|raise|lower|minimi[sz]e|maximi[sz]e|fill|sort|filter|use|try|continue|repeat")
MORE_VERBS = (r"rewind|fast forward|launch|quit|exit|install|uninstall|upload|archive|attach|remind me|schedule|restart|shut down|"
              r"log (?:in|out|off)|sign (?:in|out)|lock|enable|disable|connect|highlight|replace|convert|compare|calculate|empty|"
              r"cancel (?:the|my|this|that|it)|book (?:an?|the|me)|draft|forward|update|speed (?:it|this|up)|slow (?:it|this|down)|"
              r"bring (?:up|back)|put (?:on|it on|the video on)|give me (?:a|the) (?:summary|list)|get me (?:directions|the)|"
              r"mark (?:it|this|that|all|as)|(?:like|subscribe to) (?:this|the) (?:video|channel)|do (?:it|that) again|"
              r"(?:watch|print|email|google|message|text|share|fix) (?!(?:is|it|this|out|me|your)\b)\w+|(?:print|share|email) this \w+")
# "Let's go", "I want to thank…" is talk; "let's open the calendar" is not.
WANTED = (r"(?:open|play|search|scroll|watch|close|pause|skip|send|write|check|change|book|find my|see my|"
          r"go (?:back )?to (?:youtube|google|gmail|my|the (?:next|last|first|results)))\b")
LEAD = re.compile(
    r"^(?:(?:um+|uh+|oh|hey|hello|hi|actually|wait|alright|all right|right|well|great|perfect|thanks|thank you|so|yes|yeah|no|"
    rf"also|next(?=[\s,]+\w)(?!\s+{THING}\b)|after that|and then|then|now|and|okay|ok|please|kindly|just|(?:can|could|will|would) you|"
    r"i(?: want| need| would like|'d like) you to|"
    rf"i(?: want| need| would like|'d like) to(?=\s+{WANTED})|let'?s(?=\s+{WANTED}))[\s,.!]+)*", re.I)
ORDER = re.compile(
    rf"^(?:(?:{VERBS}|{MORE_VERBS})\b"
    rf"|(?:the )?(?:first|second|third|fourth|fifth|sixth|last|next|previous|\d+(?:st|nd|rd|th)?) {THING}\b"
    r"(?!.*\b(?:is|are|was|were|has|have|had|will|got|came|says?)\b)"
    rf"|(?:next|previous)(?: {THING})?(?: please)?\W*$"
    r"|(?:(?:video|result|link) \d+|(?:(?:video|result|link) )?number (?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)|the (?:last|other|first) one"
    r"|the one (?:on|in|at) the \w+)\W*$)", re.I)
QUESTION = re.compile(
    r"^(?:(?:what|who|where|when|which|why|how|is there|are there|do i have|am i free|is (?:my|it going to)|does (?:this|the))"
    r"(?:'s|'re)?\b(?:[^.!?]|\.(?=\w))*\?"
    r"|(?:(?:what|where|who|when)(?:'s| is)|how (?:do i|much|many|tall|long|far)|what time) (?:[^.!?]|\.(?=\w))*[.?]?)$", re.I)
TO_PEOPLE = re.compile(r"\b(?:you|your|we|us|our|he|she|him|her|they|guys)\b"
                       r"|^(?:(?:what|who|where|how)(?:'s| is| was) (?:it|that|he|she|going on|wrong|happening|the matter)"
                       r"(?: (?:here|for|going|sound|noise))?|who is this|what's that noise)\W*$", re.I)
# What videos and people say that starts like an order.
CHATTER = re.compile(
    r"^(?:make sure (?:you|to|that)\b|check (?:it |this |that )?out\b(?! (?:on|in)\b)|take care|go ahead|tell me about it|turns out"
    r"|(?:hit|click|press|tap|smash) (?:on )?(?:the |that )?(?:like|bell|subscribe|notification)\b.*\b(?:and|if|so)\b"
    r"|look(?:,| at (?:that|him|her|them|you)\b| (?:guys|man)\b| at this\W*$)|try (?:to |and )?imagine"
    # "Take a screenshot", "look up trains", "go to my mail"; not "take a deep breath", "look how small it is", "go home".
    r"|take (?!an? (?:screenshot|note|picture|photo)|me to|this\b)|look (?!up\b|for\b|in\b|on\b|through\b|at (?:this|the|my)\b)"
    r"|take this\W*$|look for(?:ward)?\W*$|look at (?:this|the|my) (?:size|back|front|face|way|difference|thing)\b"
    r"|go (?!to\b|back\b|forward\b|up\b|down\b|full\b|through\b|there\b|on (?:youtube|google|the)\b)|go to (?:hell|bed|sleep|work|school|your room)\b"
    r"|go!|tell (?:him|her|them|your)\b|stop (?:\w+ing|right)\b"
    r"|(?:write|type) (?:this|that|it) down|type [12] diabetes|(?:show|move|start)s?\W*$)"
    r"|\b(?:(?:link|code|button)s? (?:down )?below|(?:use|using|with) (?:my |the |our )?(?:promo |discount )?(?:code|link)\b"
    r"|promo code|for free\b|free trial|\d+ ?(?:%|percent) off|never miss|(?:click|tap|hit|press) (?:on )?the link in the description)",
    re.I)
# One word on its own that would press a key with something to lose: it needs "Hey Sky", or the shortcut.
RISKY_WORD = re.compile(r"^\W*(?:cut|delete|backspace|enter|return|escape|tab|space|home|end|paste|print|save|undo|redo|remove|send"
                        r"|bold|italic|underline)(?: (?:it|this|that))?\W*$", re.I)
STOP = re.compile(r"^\W*(?:please )?(?:stop|cancel)(?: (?:it|that|this|now|please|the task))*\W*$", re.I)

FILLER = re.compile(r"^(?:(?:um+|uh+|oh|well|hey)[\s,.]+)+", re.I)
YES = re.compile(r"^(?:(?:yes|yeah|yep|yup|allow|do it|go ahead|sure|okay|ok|confirm|approve|alright|all right|right)\b[\s,.!]*)+", re.I)
AFTER_YES = re.compile(r"^(?:(?:and|then|now|please|thanks|thank you|you can|that's|that is|fine|good|correct|great|it|that|this|one)\b[\s,.!]*)*"
                       rf"(?:(?:{VERBS}|allow|do|confirm|approve) .*|(?:send|delete))?$", re.I)
MAX_YES = 6  # words after the yes
NO = re.compile(r"^(?:no|nope|deny|don't|do not|stop|cancel|wait)\b", re.I)
MISHEARD_NO = re.compile(r"^\W*(?:know|noh?|nu|nah|now)\W*$", re.I)  # how a "no" on its own is often written down
PLAIN_NO = re.compile(r"^(?:no|nope|deny|wait)\b(\s*[,.!;:])?\s*(.*)$", re.I | re.S)
REFUSES = re.compile(r"\b(?:no|nope|not|don't|do not|never|stop|cancel|wait|deny)\b", re.I)


def _plain(text: str) -> str:
    return text.strip().replace("\u2019", "'")


def is_order(text: str, longest: int | None = MAX_ORDER) -> bool:
    """"Scroll to the fifth video", "what's on my calendar?": something to do, not something said in the room."""
    said = LEAD.sub("", _plain(text))
    if RISKY_WORD.match(said) or CHATTER.search(said):
        return False
    if parse(text) is not None:
        return True
    if QUESTION.match(said):
        return 3 <= len(said.split()) <= MAX_QUESTION and TO_PEOPLE.search(said) is None
    return (longest is None or len(said.split()) <= longest) and ORDER.match(said) is not None


def may_be_order(text: str) -> bool:
    """With the computer in another language than English, every sentence may be an order."""
    return is_order(text) or not (os.environ.get("SKYHOP_LANGUAGES") or "en").lower().startswith("en")


def may_be_reply(text: str) -> bool:
    """Skyhop asked something, and "the blue one" or "tomorrow at five" may answer it."""
    return is_order(text) or len(text.split()) <= MAX_REPLY and CHATTER.search(_plain(text)) is None


# Only what nobody says to Skyhop: losing the user's own words is worse than hearing a video's.
VIDEO = re.compile(r"\b(?:welcome (?:back )?to|welcome back|my channel|this channel|hey (?:guys|everyone|everybody)|hello everyone|hit (?:the )?(?:like|bell)"
                   r"|subscribe|link in the (?:description|bio)|links? (?:down )?below|promo code|today's (?:video|sponsor)|sponsored by)\b", re.I)
TELL = re.compile(r"^(?:tell|ask|let) (?:him|her|them)\b(?: \S+){2}", re.I)


def is_video(text: str) -> bool:
    return VIDEO.search(_plain(text)) is not None


def may_follow(text: str) -> bool:
    """Soon after a task: "tell him that I'm late" is talk at any other time."""
    return is_order(text, longest=None) or TELL.match(LEAD.sub("", _plain(text))) is not None and not is_video(text)


# A sentence that stops here goes on: "send it to…", "open the mail and…".
UNFINISHED = re.compile(r"(?:,|\.\.\.|\u2026|\b(?:and|then|or|but|so|because|if|when|that|which|to|the|an?|my|your|his|her|their|this|with|for|from|"
                        r"in|on|at|of|by|about|into|like|as|also|plus|is|are|called|named|saying|um+|uh+)\W*)$", re.I)
COMPLETE, SHORT, LONG, GOES_ON, NAME = 0.7, 1.5, 2.5, 3.5, 1.2  # seconds of quiet that end what is said to Skyhop
SHORT_ORDER = 12  # words


def quiet_after(text: str, complete: bool = False) -> float:
    """How long to wait for more. A known command is done at once; someone who explains a lot stops to think."""
    if not text:
        return NAME
    if complete:
        return COMPLETE
    if UNFINISHED.search(text.strip()):
        return GOES_ON
    return SHORT if len(text.split()) <= SHORT_ORDER else LONG


def is_stop(text: str) -> bool:
    return STOP.match(text) is not None


def verdict(text: str) -> tuple[bool | None, str]:
    """An answer to "Allow this?": allowed or not, None when it is neither, and what the user wants instead.

    Anything that holds a refusal is one: "okay, stop" and "yeah, no" allow nothing.
    """
    said = FILLER.sub("", _plain(text))
    if MISHEARD_NO.match(said):
        return False, ""
    if NO.match(said):
        plain = PLAIN_NO.match(said)
        if plain is None:  # "don't delete the file" is passed on whole, or the AI would hear "delete the file"
            return False, said if re.match(r"(?:don't|do not) \w+ \w+", said, re.I) else ""
        rest = plain[2].strip(" ,.!?")
        return False, rest if plain[1] or is_order(rest) else ""
    yes = YES.match(said)
    if yes is None:
        return None, ""
    rest = said[yes.end():].strip(" ,.!?")
    if len(rest.split()) > MAX_YES:  # "okay, so today we are going to look at…" is a video
        return None, ""
    if REFUSES.search(rest):
        return False, ""
    return (True if AFTER_YES.match(rest) else None), ""
