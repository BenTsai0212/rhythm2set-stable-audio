"""The words added to each clip's prompt.

Edit these by ear. A clip's prompt is: the description, the words for its column, the words
for its part, any extra words given with ``--words``, and the fixed ending.
"""

COLUMN_WORDS: dict[str, str] = {
    "home": "",
    "laid-back": "laid-back, slower feel, spacious, deep, sparse",
    "driving": "driving, pushed, energetic, pulsing",
}

PART_WORDS: dict[str, str] = {
    "verse": "",
    "chorus": "fuller arrangement, more layers, lifted",
}

# The API has no negative prompt field, so "no drums" goes into the prompt itself.
ENDING = "{bpm} BPM, instrumental, no drums, no percussion"
