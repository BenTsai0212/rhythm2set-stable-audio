"""The words added to each clip's prompt.

Edit these by ear. A clip's prompt is: the lead words, the words for its part, the
description, the words for its column, any extra words given with ``--words``, and the
tempo last. For example:
``instrumental, no drums, <part>, <description>, <column>, <extra>, 88 BPM``.

Excluding drums works when "no drums" leads the prompt and drums are not mentioned again:
after a long description it comes too late (#9). So nothing after ``LEAD`` (part words,
column words, ``ENDING``) may mention drums or percussion. The column and part words
describe the sound rather than give instructions, and avoid words that could change the
tempo. The chorus words come before the description so that the chorus differs from its
verse; they name sounds meant to suit most styles, and style-specific instruments are
added by the musician with ``--words``.
"""

# The API has no negative prompt field, so "no drums" goes into the prompt itself,
# at the very start.
LEAD = "instrumental, no drums"

COLUMN_WORDS: dict[str, str] = {
    "home": "",
    "laid-back": (
        "stripped-back, spacious, deep sub bass, long reverb tails, tape echo, hazy, unhurried"
    ),
    "driving": "euphoric, driving, pulsing synth bass, bright, insistent, forward momentum",
}

PART_WORDS: dict[str, str] = {
    "verse": "",
    "chorus": (
        "anthemic, euphoric, soaring lead melody, lush string section, busy melodic bassline, "
        "big and full, climax"
    ),
}

ENDING = "{bpm} BPM"
