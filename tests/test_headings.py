"""Document structure a Word file shows by its look rather than its styles.

Seen in a real report (a B.Sc. project, test_paper2.docx): the cover page's
CERTIFICATE was the only Title paragraph, so every chunk was labelled
"CERTIFICATE › ..."; chapters and sections were bold text, not headings; and
body paragraphs were in Heading 1, so 42 chunks carried a sentence from the
introduction as their section.
"""

from esamkit.chunking import chunk_markdown, has_own_title
from esamkit.docmodel import Para, to_markdown
from esamkit.word_docx import parse_docx

from wordfiles import make_docx, p

TITLE = "ANTHROPOMETRIC EVALUATION OF THE CLASSROOM DESK FOR PRIMARY SCHOOLS"


def para(text, kind="text", bold=False, level=0, number=""):
    return Para(runs=[(text, bold)], kind=kind, level=level, number=number)


def bold(text, **kw):
    return para(text, bold=True, **kw)


def headings(markdown):
    return [line for line in markdown.splitlines() if line.startswith("#")]


def report():
    """The shape of the real report, cut down."""
    return [
        bold("University of Benghazi"), bold("Faculty of Engineering"),
        bold(TITLE), para("B. Sc. PROJECT"), bold("By"), bold("MALEHA M. BELKHEAR"),
        bold("University of Benghazi"), bold(TITLE),
        bold("PROJECT SUBMITTED IN PARTIAL FULFILLMENT OF THE REQUIREMENTS FOR THE AWARD OF B.Sc. DEGREE"),
        para("CERTIFICATE", kind="title"),
        para("The project entitled:", kind="title"),
        bold(TITLE),
        para("Date: 10 / 9 / 2015. Signature", kind="title"),
        para("Abstract", kind="heading", level=1),
        para("The objective of this project work comes within a wider ongoing study."),
        bold("CHAPTER ONE"), bold("INTRODUCTION"),
        bold("Motivations", kind="list", level=1, number="1.1"),
        para("Recent studies concerned with anthropometric evaluation of designs of school furniture showed "
             "considerable mismatches between schoolchildren anthropometrics and the furniture they use.",
             kind="heading", level=1),
        para("The project report ends with chapter four, which covers the conclusions and recommendations.",
             kind="heading", level=1),
        bold("CHAPTER TWO"), bold("METHOD"),
        bold("2.1 Participants"),
        para("The studied sample includes a total of 120 students."),
        bold("3.2.1 Calculations of the acceptable upper and lower limits"),
        para("4.1 Conclusions", kind="heading", level=1),
        para("Seat height was too high for most students."),
        bold("REFERENCES"),
        para("[1] Agha, S., School furniture match to students' anthropometry, 2010."),
        bold("APPENDIX"), bold("ANTHROPOMETRIC DATA FOR THE STUDENTS"),
        para("Table A.1 Anthropometric data for fourth grade female students (in cm)."),
    ]


def test_a_report_gets_its_title_chapters_and_sections_back():
    assert headings(to_markdown(report())) == [
        f"# {TITLE}",                          # the cover page's title, not CERTIFICATE
        "## CERTIFICATE",
        "## Abstract",
        "## CHAPTER ONE: INTRODUCTION",
        "### 1.1 Motivations",                 # a bold list item numbered 1.1
        "## CHAPTER TWO: METHOD",
        "### 2.1 Participants",
        "#### 3.2.1 Calculations of the acceptable upper and lower limits",
        "### 4.1 Conclusions",                 # Heading 1, but its number says it sits under a chapter
        "## REFERENCES",
        "## APPENDIX: ANTHROPOMETRIC DATA FOR THE STUDENTS",
    ]


def test_body_text_in_a_heading_style_is_text_again():
    markdown = to_markdown(report())
    assert "\n\nRecent studies concerned with" in markdown
    assert "\n\nThe project report ends with chapter four" in markdown
    assert "\n\nThe project entitled:" in markdown          # the rest of the CERTIFICATE page


def test_chunks_carry_the_real_title_and_section():
    chunks = chunk_markdown(to_markdown(report()), title="test_paper2")
    by_text = {c.split("\n", 1)[1][:30]: c.split("\n", 1)[0] for c in chunks}
    assert by_text["The studied sample includes a "] == f"[{TITLE} › 2.1 Participants]"
    assert by_text["Seat height was too high for m"] == f"[{TITLE} › 4.1 Conclusions]"


def test_what_is_not_a_heading_stays_text():
    blocks = [
        para("Brake ECU interface", kind="title"),
        bold("2.1 The software shall report the fault within 50 ms."),   # a sentence: ends in a full stop
        Para(runs=[("Table 2.1", True), (" Summary of schools", False)]),  # only partly bold
        bold("2.2 " + " ".join(["word"] * 16)),                          # too long for a heading
        para("2.3 Timing"),                                             # not bold
        bold("17917 MALEHA"),                                           # digits, but not a section number
    ]
    assert headings(to_markdown(blocks)) == ["# Brake ECU interface"]


def test_an_apa_cover_page_with_a_plain_title():
    # test_paper3.docx: nothing on the cover is bold.
    title = ("Tech vs. Teacher: The academic success of instructional reading technology use "
             "among fourth grade students in a Tier 2 intervention program")
    blocks = [para("Running head: TECH VS. TEACHER"), para(title), para("by"), para("Cindy Girard"),
              para("California State University San Marcos"), para("April 26, 2015"),
              para("Abstract", kind="heading", level=1), para("New technology is coming onto the market."),
              para("Chapter 1: Definition of Problem", kind="heading", level=1)]
    assert headings(to_markdown(blocks)) == [f"# {title}", "## Abstract", "## Chapter 1: Definition of Problem"]


def test_a_paragraph_before_the_first_heading_is_not_taken_for_a_title():
    blocks = [para("Memo"), para("To all staff"), para("This note explains how the new brake test rig is booked."),
              para("Booking", kind="heading", level=1), para("Use the form.")]
    assert headings(to_markdown(blocks)) == ["# Booking"]


def test_no_guessed_title_without_a_heading_or_when_the_id_line_names_the_document():
    lines = [para("Some opening line here"), para("Another plain line of text"), para("A third plain line here")]
    assert headings(to_markdown(lines)) == []                                  # no heading: no cover page
    named = [para("ICD-X-001 — Brake bus"), *lines, para("Scope", kind="heading", level=1)]
    assert headings(to_markdown(named)) == ["# ICD-X-001 — Brake bus", "## Scope"]


def test_no_cover_page_no_guessed_title():
    blocks = [bold("A short bold line"), para("Introduction", kind="heading", level=1), para("Text.")]
    assert headings(to_markdown(blocks)) == ["# Introduction"]


def test_a_markdown_file_whose_only_top_heading_is_a_cover_page_does_not_name_itself():
    text = "# CERTIFICATE\n\nSigned.\n\n## Results\n\nNumbers."
    assert not has_own_title(text)
    assert chunk_markdown(text, title="report")[0].startswith("[report › CERTIFICATE]")


def test_the_same_from_a_docx():
    def b(text):                                         # a paragraph that is one bold run
        return p(bold_prefix=text)

    body = (b(TITLE) + b("University of Benghazi") + b(TITLE)
            + p("CERTIFICATE", style="Title") + p("The project entitled:", style="Title")
            + p("Intro", style="Heading1"))
    blocks, _ = parse_docx(make_docx(body))
    assert headings(to_markdown(blocks)) == [f"# {TITLE}", "## CERTIFICATE", "## Intro"]
