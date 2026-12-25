"""B25 job 8 (apccs #604), idea 1: the new made-up questions.

Made-up data only. Four new long made-up papers, each with twelve
sections; the answer to each question sits inside one section. These
questions are new for this job: they are not the B22 passage questions
(eval gold set or test_uclrcde_passages.py) and not the gold set.

Each question carries the short phrase a person might type into today's
exact-phrase search, so the "without the idea" arm is measured the way
today's search is really used: `search_locked_documents` matches the
phrase as a quoted phrase. The "with the idea" arm gets the question in
the person's own words, the way passage search is meant to be used.
"""

from __future__ import annotations

FILLER = ("The office keeps a copy of this booklet for anyone who asks. "
          "The rules are read aloud at the spring meeting. "
          "Visitors sign the book at the gate. Keep your papers in a dry place.")

LONG_DOCS = {
    "J8-DOC-1": [
        ("1", "Stall licences are renewed at the market office each spring."),
        ("2", FILLER),
        ("3", "A stall licence expires on the last day of April each year."),
        ("4", FILLER),
        ("5", "The fee for a weekend stall is eighteen dollars a day."),
        ("6", FILLER),
        ("7", "A stall holder may lend the stall to a family member only with written permission from the market office."),
        ("8", FILLER),
        ("9", "Stalls must be cleared and swept within one hour of the closing bell."),
        ("10", FILLER),
        ("11", "A lost licence card is replaced at the market office for three dollars."),
        ("12", FILLER),
    ],
    "J8-DOC-2": [
        ("1", "Library cards are issued at the front desk on the ground floor."),
        ("2", FILLER),
        ("3", "A borrowed book is due back three weeks after the day it is taken out."),
        ("4", FILLER),
        ("5", "The fine for a late DVD is one dollar for each day it is late."),
        ("6", FILLER),
        ("7", "Children under twelve may borrow up to four picture books at one time."),
        ("8", FILLER),
        ("9", "A reserved book is held at the front desk for five days."),
        ("10", FILLER),
        ("11", "Study rooms are booked in person at the front desk, up to a week ahead."),
        ("12", FILLER),
    ],
    "J8-DOC-3": [
        ("1", "Snow route signs are posted on the lamp posts along Aldergrove's main streets."),
        ("2", FILLER),
        ("3", "When the snow route is declared, cars must be off the street by ten in the evening."),
        ("4", FILLER),
        ("5", "A car left on a snow route overnight may be towed to the works yard on Pine Street."),
        ("6", FILLER),
        ("7", "Residents with no driveway may park free at the community hall lot during a snow route."),
        ("8", FILLER),
        ("9", "The snow route ends when the ploughs have passed twice and the office posts the all-clear."),
        ("10", FILLER),
        ("11", "A snow route ticket costs forty-five dollars if paid within fourteen days."),
        ("12", FILLER),
    ],
    "J8-DOC-4": [
        ("1", "Campground permits are sold at the island ferry dock office."),
        ("2", FILLER),
        ("3", "A tent site may be kept for at most ten nights in a row."),
        ("4", FILLER),
        ("5", "Fires are allowed only inside the stone fire rings at each site."),
        ("6", FILLER),
        ("7", "Quiet hours begin at ten in the evening and end at seven in the morning."),
        ("8", FILLER),
        ("9", "A camper who leaves early is refunded half the remaining nights if they tell the dock office two days ahead."),
        ("10", FILLER),
        ("11", "Dogs must be kept on a lead no longer than two metres anywhere in the campground."),
        ("12", FILLER),
    ],
}

# (qid, question in the person's words, phrase for today's exact-phrase
# search, expected doc, expected section)
QUESTIONS = [
    ("J8-Q01", "Where do I renew my stall licence?", "renew my stall licence", "J8-DOC-1", "1"),
    ("J8-Q02", "When does my stall licence expire?", "stall licence expire", "J8-DOC-1", "3"),
    ("J8-Q03", "How much is a weekend stall for one day?", "weekend stall one day", "J8-DOC-1", "5"),
    ("J8-Q04", "Can my brother run my stall for me?", "brother run my stall", "J8-DOC-1", "7"),
    ("J8-Q05", "How long do I have to clear my stall after closing?", "clear my stall after closing", "J8-DOC-1", "9"),
    ("J8-Q06", "What does a replacement licence card cost?", "replacement licence card cost", "J8-DOC-1", "11"),
    ("J8-Q07", "Where do I get a library card?", "get a library card", "J8-DOC-2", "1"),
    ("J8-Q08", "How long can I keep a borrowed book?", "keep a borrowed book", "J8-DOC-2", "3"),
    ("J8-Q09", "What is the fine for a late DVD?", "late DVD fine per day", "J8-DOC-2", "5"),
    ("J8-Q10", "How many picture books can my child borrow?", "picture books can my child borrow", "J8-DOC-2", "7"),
    ("J8-Q11", "How long will the library hold my reserved book?", "hold my reserved book", "J8-DOC-2", "9"),
    ("J8-Q12", "How far ahead can I book a study room?", "book a study room ahead", "J8-DOC-2", "11"),
    ("J8-Q13", "Where are the snow route signs?", "snow route signs posted", "J8-DOC-3", "1"),
    ("J8-Q14", "By what time must cars be off the street when the snow route is declared?", "cars off the street by", "J8-DOC-3", "3"),
    ("J8-Q15", "Where is a towed car taken?", "towed car taken to", "J8-DOC-3", "5"),
    ("J8-Q16", "Where can I park free if I have no driveway?", "park free no driveway", "J8-DOC-3", "7"),
    ("J8-Q17", "How do I know the snow route has ended?", "snow route has ended", "J8-DOC-3", "9"),
    ("J8-Q18", "How much is a snow route ticket paid early?", "snow route ticket paid early", "J8-DOC-3", "11"),
    ("J8-Q19", "Where do I buy a campground permit?", "buy a campground permit", "J8-DOC-4", "1"),
    ("J8-Q20", "How many nights in a row can I stay at a tent site?", "nights in a row tent site", "J8-DOC-4", "3"),
    ("J8-Q21", "Where can I light a fire at my site?", "light a fire at my site", "J8-DOC-4", "5"),
    ("J8-Q22", "When do quiet hours start?", "quiet hours start at", "J8-DOC-4", "7"),
    ("J8-Q23", "Can I get money back if I leave early?", "money back leave early", "J8-DOC-4", "9"),
    ("J8-Q24", "How long can my dog's lead be?", "dog lead how long", "J8-DOC-4", "11"),
]


def long_text(sections) -> str:
    """One long paper: a 'Rule N.' line per section, as in the B22 set."""
    return "".join(f"Rule {number}. {text}\n" for number, text in sections)
