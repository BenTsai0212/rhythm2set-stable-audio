"""The words added to each clip's prompt.

Edit these by ear. A clip's prompt is: the description, the lead words, the words for its
column, the words for its part, any extra words given with ``--words``, and the tempo last.
For example: ``<description>, instrumental, no drums, <column>, <part>, <extra>, 88 BPM``.

Excluding drums works when "no drums" comes early and drums are not mentioned again, so
nothing after ``LEAD`` (column words, part words, ``ENDING``) may mention drums or
percussion. The column and part words describe the sound rather than give instructions,
and avoid words that could change the tempo.
"""

# The API has no negative prompt field, so "no drums" goes into the prompt itself,
# directly after the description.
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
    "chorus": "full lush arrangement, layered, wide stereo, soaring lead melody, triumphant",
}

ENDING = "{bpm} BPM"
