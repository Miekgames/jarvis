"""Documents JARVIS writes: real Word, Excel, PDF and text files in the owner's documents folder."""
from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest

from backend.ai.tools import writer_tools
from backend.ai.tools.writer_tools import document_match, document_named_said, document_said
from backend.documents import formats
from backend.documents.index import GRANTS, DocumentIndex
from backend.documents.writer import DocumentError, DocumentWriter, clean, file_name, gaps, split_title
from backend.services.files import FileService, PathNotAllowed
from backend.services.fileops import FileOpsService

LETTER = """TITLE: Letter to landlord

9 December 2026

Dear [landlord's name],

The heating has **not worked** since Monday.

Yours sincerely,
Sam"""

LIST = """TITLE: Camping packing list

# Camping packing list

## Sleeping

- Tent
- Sleeping bag

## Cooking

1. Stove
2. Gas

| Item | Who |
| --- | --- |
| Map | Sam |"""

BILLS = """TITLE: Monthly bills

| Bill | Amount | Share |
| --- | --- | --- |
| Rent | $1,200.00 | 80% |
| Phone | $30 | 20% |
| Total | | |"""


class Ask:
    """Stands in for the model: gives back each reply in turn and keeps what it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked = []

    async def __call__(self, prompt, system="", **options):
        self.asked.append((prompt, system))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def home(tmp_path_factory):
    """A folder of the owner's own, outside the ones JARVIS may use."""
    return tmp_path_factory.mktemp("mydocs").resolve()


@pytest.fixture
async def desk(settings, db, settings_store, home):
    files = FileService(settings)
    index = DocumentIndex(db, files, None, settings_store)
    await index.add_folder(str(home), grant=True)

    def make(*replies):
        return DocumentWriter(settings_store, files, index, Ask(*replies) if replies else None, settings.DATA_DIR,
                              owner_name="Sam")

    yield make
    for task in list(index._running.values()):
        task.cancel()
    await asyncio.sleep(0)


# ===========================================================================
# the folder they added
# ===========================================================================
async def test_a_folder_outside_is_refused_until_the_owner_allows_it(settings, db, settings_store, home):
    files = FileService(settings)
    index = DocumentIndex(db, files, None, settings_store)
    assert index.needs_allowing(str(home)) and not files.is_allowed(str(home))
    with pytest.raises(PathNotAllowed, match="Documents screen"):
        await index.add_folder(str(home))
    added = await index.add_folder(f'"{home}"', grant=True)
    assert added["path"] == str(home) and files.is_allowed(str(home / "a.txt"))
    assert not index.needs_allowing(str(home))
    assert not files.is_allowed(str(home.parent)), "only that folder"

    ops = FileOpsService(db, settings)
    ops.files = files
    assert home in ops._roots()

    # Remembered for next time...
    again = FileService(settings)
    later = DocumentIndex(db, again, None, settings_store)
    assert not again.is_allowed(str(home))
    await later.allow_granted()
    assert again.is_allowed(str(home))

    # ...until it's taken away, which counts at once and stays that way.
    assert await index.remove_folder(str(home))
    assert not files.is_allowed(str(home)) and home not in ops._roots()
    assert await settings_store.get(GRANTS) == []


async def test_folders_that_can_never_be_allowed(settings, tmp_path):
    files = FileService(settings)
    home = Path.home()
    for bad in (Path(home.anchor), home.parent, home / "AppData" / "Roaming", home / ".ssh", tmp_path, tmp_path.parent,
                tmp_path / "inside"):
        with pytest.raises(PathNotAllowed):
            files.allow(str(bad))
    import os
    if os.name == "nt":
        for bad in (os.environ["SystemRoot"], os.environ["ProgramFiles"], r"\\server\share\docs"):
            with pytest.raises(PathNotAllowed):
                files.allow(bad)
    with pytest.raises(PathNotAllowed, match="whole path"):
        files.allow("docs")
    assert files.allowed == []


async def test_a_folder_inside_the_usual_ones_needs_no_allowing(settings, db, settings_store, tmp_path):
    files = FileService(settings)
    index = DocumentIndex(db, files, None, settings_store)
    (tmp_path / "notes").mkdir()
    await index.add_folder(str(tmp_path / "notes"), grant=True)
    assert await index.granted() == [] and files.allowed == []
    for task in list(index._running.values()):
        await task


# ===========================================================================
# the files themselves
# ===========================================================================
def test_word_documents_have_real_headings_lists_and_tables():
    import docx

    made = docx.Document(io.BytesIO(formats.to_docx(formats.blocks_of(split_title(LIST)[1]), "Camping", "Sam")))
    styles = [(p.style.name, p.text) for p in made.paragraphs if p.text]
    assert ("Heading 1", "Camping packing list") in styles and ("Heading 2", "Sleeping") in styles
    assert ("List Bullet", "Tent") in styles and ("List Number", "Stove") in styles
    assert [[c.text for c in r.cells] for r in made.tables[0].rows] == [["Item", "Who"], ["Map", "Sam"]]
    assert made.core_properties.author == "Sam"


def test_each_numbered_list_starts_at_one():
    import docx

    made = docx.Document(io.BytesIO(formats.to_docx(formats.blocks_of("1. a\n2. b\n\nThen\n\n1. c\n2. d"))))
    ids = [p._p.pPr.numPr.numId.val for p in made.paragraphs if p.style.name == "List Number"]
    assert len(ids) == 4 and ids[0] == ids[1] != ids[2] == ids[3]


def test_a_word_document_reads_back_as_it_was_written(tmp_path):
    for source in (split_title(LIST)[1], split_title(LETTER)[1]):
        path = tmp_path / "a.docx"
        path.write_bytes(formats.build("docx", source))
        assert formats.read(path) == source


def test_a_letters_address_keeps_its_lines():
    assert formats.blocks_of("12 High Street\nLeeds\n\nDear Sam,")[0].text == "12 High Street\nLeeds"


def test_spreadsheets_have_numbers_and_totals_that_add_up():
    import openpyxl

    sheet = openpyxl.load_workbook(io.BytesIO(formats.build("xlsx", split_title(BILLS)[1], "Monthly bills"))).active
    assert sheet.title == "Monthly bills"
    assert sheet["B2"].value == 1200 and "$" in sheet["B2"].number_format and sheet["C2"].value == 0.8
    assert sheet["B4"].value == "=SUM(B2:B3)" and sheet["A4"].value == "Total"


def test_a_spreadsheet_reads_back_and_totals_survive(tmp_path):
    import openpyxl

    path = tmp_path / "bills.xlsx"
    path.write_bytes(formats.build("xlsx", split_title(BILLS)[1], "Monthly bills"))
    text = formats.read(path)
    assert "| Rent | $1,200.00 | 80% |" in text and "=SUM(B2:B3)" in text
    path.write_bytes(formats.build("xlsx", text.replace("| Total", "| Gas | $50 | 5% |\n| Total"), "Monthly bills"))
    sheet = openpyxl.load_workbook(str(path)).active
    assert sheet["B4"].value == 50 and sheet["B5"].value == "=SUM(B2:B4)", "the total covers the new row"


def test_a_cell_can_only_do_plain_sums():
    import openpyxl

    text = ("| Thing | Value |\n| --- | --- |\n| a | =HYPERLINK(\"http://x.test\",\"go\") |\n"
            "| b | =cmd|'/c calc'!A0 |\n| c | =B2*2 |\n| d | =WEBSERVICE(\"http://x.test\") |\n| e | 007 |")
    sheet = openpyxl.load_workbook(io.BytesIO(formats.build("xlsx", text))).active
    types = {sheet.cell(row=y, column=1).value: sheet.cell(row=y, column=2).data_type for y in range(2, 7)}
    assert types == {"a": "s", "b": "s", "c": "f", "d": "s", "e": "s"}
    assert sheet["B6"].value == "007"


def test_text_files_have_no_marks():
    text = formats.build("txt", split_title(LETTER)[1]).decode()
    assert "**" not in text and "not worked" in text


def test_the_page_behind_a_pdf_is_only_words():
    page = formats.to_html(formats.blocks_of("# Hi\n\n<script>alert(1)</script>\n\n- **a** & b"), "x</title><script>")
    assert "<script" not in page and "&lt;script&gt;" in page and "<b>a</b> &amp; b" in page
    assert "default-src 'none'" in page


def test_no_browser_means_no_pdf(monkeypatch):
    def none():
        raise SystemExit("No Edge or Chrome found")

    monkeypatch.setattr("backend.autonomy.browser_check.find_browser", none)
    with pytest.raises(formats.FormatError, match="Edge or Chrome"):
        formats.build("pdf", "hello")


# ===========================================================================
# what the model says around it
# ===========================================================================
def test_only_the_document_is_kept():
    assert clean("<think>hmm</think>\nSure! Here's your letter:\n\nDear Sam,\n\nHello.\n\nLet me know if you'd like changes!") \
        == "Dear Sam,\n\nHello."
    assert clean("```markdown\n# A\n\ntext\n```") == "# A\n\ntext"
    assert clean("Here is the key.") == "Here is the key.", "never down to nothing"
    assert split_title("**TITLE:** Packing list.docx\n\n# x") == ("Packing list", "# x")
    assert gaps("Dear [name], [x] done, see [this](http://a.test) [name]") == ["name"]


def test_names_windows_accepts():
    assert file_name('Q1/Q2: "plan"?') == "Q1 Q2 plan"
    assert file_name("con") == "Document con" and file_name("...") == "Document"
    assert len(file_name("x" * 300)) == 80


# ===========================================================================
# writing, changing, undoing
# ===========================================================================
async def test_a_letter_is_written_and_saved_in_their_folder(desk, home):
    writer = desk(LETTER)
    made = await writer.create("a letter to my landlord about the heating")
    assert made["path"] == str(home / "Letter to landlord.docx") and (home / "Letter to landlord.docx").is_file()
    assert made["gaps"] == ["landlord's name"]
    prompt, system = writer.ask.asked[0]
    assert "about the heating" in prompt and "Sam" in prompt and "Never invent" in system and "letter" in system
    assert "not worked" in formats.read(Path(made["path"]))
    listed = await writer.list()
    assert [d["title"] for d in listed] == ["Letter to landlord"] and listed[0]["exists"]


async def test_nothing_is_ever_written_over(desk, home):
    (home / "Plan.docx").write_text("theirs")
    writer = desk()
    first = await writer.create("Buy milk", title="Plan", exact=True)
    second = await writer.create("Buy eggs", title="Plan", exact=True)
    assert [Path(d["path"]).name for d in (first, second)] == ["Plan (2).docx", "Plan (3).docx"]
    assert (home / "Plan.docx").read_text() == "theirs"


async def test_titles_and_paths_are_kept_encrypted(desk, settings_store, monkeypatch):
    monkeypatch.setattr("backend.documents.writer.protect", lambda v: "enc1:" + v[::-1])
    monkeypatch.setattr("backend.documents.writer.reveal", lambda v: v[5:][::-1])
    writer = desk()
    await writer.create("private words", title="Secret plan", exact=True)
    assert "Secret" not in str(await settings_store.get("documents_made"))
    assert (await writer.list())[0]["title"] == "Secret plan"


async def test_a_change_starts_from_the_file_as_it_is_now_and_can_be_undone(desk, home):
    writer = desk(LIST, "")
    made = await writer.create("a packing list for camping")
    path = Path(made["path"])
    text = formats.read(path).replace("- Tent", "- Tent\n- My own pillow")      # changed in Word since
    path.write_bytes(formats.build("docx", text))
    writer.ask.replies = [text.replace("- Sleeping bag", "- Sleeping bag\n- Sunscreen")]
    changed = await writer.change(made["id"], "add sunscreen")
    assert "My own pillow" in writer.ask.asked[-1][0]
    now = formats.read(path)
    assert "Sunscreen" in now and "My own pillow" in now and changed["undo"] == 1
    back = await writer.undo(made["id"])
    assert formats.read(path) == text and back["undo"] == 0
    with pytest.raises(DocumentError, match="no earlier version"):
        await writer.undo(made["id"])
    assert not [p for p in home.iterdir() if p.suffix == ".tmp"]


async def test_a_change_that_loses_half_the_document_is_refused(desk):
    writer = desk(LIST, "# Camping packing list\n\n- Sunscreen", "# Camping packing list\n\n- Tent")
    made = await writer.create("a packing list")
    before = Path(made["path"]).read_bytes()
    with pytest.raises(DocumentError, match="lost a good part"):
        await writer.change(made["id"], "add sunscreen")
    assert Path(made["path"]).read_bytes() == before
    await writer.change(made["id"], "make it much shorter")
    assert "Stove" not in formats.read(Path(made["path"]))


async def test_open_in_word_is_said_plainly_and_nothing_is_lost(desk, home, monkeypatch):
    writer = desk(LIST, LIST.replace("Tent", "Big tent"))
    made = await writer.create("a packing list")
    before = Path(made["path"]).read_bytes()

    def locked(*_):
        raise PermissionError(13, "in use")

    monkeypatch.setattr("backend.documents.writer.os.replace", locked)
    with pytest.raises(DocumentError, match="open in another app"):
        await writer.change(made["id"], "bigger tent")
    assert Path(made["path"]).read_bytes() == before and (await writer.get(made["id"]))["undo"] == 0
    assert sorted(p.name for p in home.iterdir()) == ["Camping packing list.docx"]


async def test_a_pdf_is_changed_from_its_own_words(desk, monkeypatch):
    monkeypatch.setattr(formats, "to_pdf", lambda blocks, title="": b"%PDF " + formats.markdown_of(blocks).encode())
    writer = desk(LETTER, "Dear Kim,\n\nThe heating has **not worked** since Monday.\n\nYours sincerely,\nSam\n\nPlease call me.")
    made = await writer.create("a letter", "pdf")
    await writer.change(made["id"], "it's to Kim, and ask them to call")
    assert b"Kim" in Path(made["path"]).read_bytes()
    back = await writer.undo(made["id"])
    assert b"landlord's name" in Path(made["path"]).read_bytes() and "landlord's name" in writer.text_of(back)


async def test_when_the_model_fails_no_file_appears(desk, home):
    writer = desk("", RuntimeError("no model loaded"), "Just words, no table.", "Still no table")
    for what, kind, says in (("a letter", "docx", "nothing to put in it"), ("a letter", "docx", "no model loaded"),
                             ("my bills", "xlsx", "no table")):
        with pytest.raises(DocumentError, match=says):
            await writer.create(what, kind)
    with pytest.raises(DocumentError, match="no AI model"):
        await desk().create("a letter")
    assert list(home.iterdir()) == [] and await writer.list() == []


async def test_where_new_ones_go(settings, db, settings_store, home, tmp_path):
    files = FileService(settings)
    index = DocumentIndex(db, files, None, settings_store)
    writer = DocumentWriter(settings_store, files, index, None, settings.DATA_DIR)
    (tmp_path / "other").mkdir()
    assert await writer.save_folder() in (Path.home() / "Documents", tmp_path.resolve())
    await index.add_folder(str(home), grant=True)
    await index.add_folder(str(tmp_path / "other"))
    assert await writer.save_folder() == home, "the first one they added"
    await writer.set_save_folder(str((tmp_path / "other").resolve()))
    assert await writer.save_folder() == (tmp_path / "other").resolve()
    with pytest.raises(DocumentError, match="Add it there first"):
        await writer.set_save_folder(str(tmp_path))
    await index.remove_folder(str((tmp_path / "other").resolve()))
    assert await writer.save_folder() == home
    for task in list(index._running.values()):
        await task


async def test_finding_one_by_its_words(desk):
    writer = desk()
    for title in ("Letter to landlord", "Camping packing list", "Monthly bills"):
        await writer.create("x", title=title, exact=True)
    assert (await writer.find("the landlord letter"))["title"] == "Letter to landlord"
    assert (await writer.find("my packing list doc"))["title"] == "Camping packing list"
    assert (await writer.find("the document"))["title"] == "Monthly bills", "the latest"
    assert await writer.find("the wedding speech") is None


async def test_a_new_document_can_be_searched_straight_away(desk, home):
    writer = desk()
    await writer.create("The boiler was serviced in March.", title="Boiler", exact=True)
    while writer.index._running:
        await asyncio.sleep(0.02)
    if not await writer.index.search("boiler serviced"):      # it was already reading when this one landed
        await writer.index.index_folder(str(home))
    assert (await writer.index.search("boiler serviced"))[0]["file"] == "Boiler.docx"


# ===========================================================================
# saying it
# ===========================================================================
@pytest.mark.parametrize("said,kind,what", [
    ("write me a letter to my landlord about the broken heating", "docx", "a letter to my landlord about the broken heating"),
    ("Can you make a Word doc about camping food?", "docx", "camping food"),
    ("make a spreadsheet of my monthly bills", "xlsx", "my monthly bills"),
    ("create a document for my job interview notes", "docx", "a document for my job interview notes"),
    ("write a packing list for camping as a PDF please", "pdf", "a packing list for camping"),
    ("I need a cover letter for a barista job", "docx", "a cover letter for a barista job"),
    ("make me a budget template in excel spreadsheet format", "xlsx", "a budget template"),
    ("make an excel sheet with my workouts for the week", "xlsx", "my workouts for the week"),
])
def test_asking_for_one(said, kind, what):
    tool, args = document_said(said)
    assert tool == "create_document" and args["kind"] == kind and args["what"] == what and not args.get("exact")


def test_exact_words_titles_and_the_last_answer():
    assert document_said("make a text file that says: gate code is on the fridge")[1] == {
        "what": "gate code is on the fridge", "kind": "txt", "title": "", "exact": True}
    assert document_said("make a word doc called Trip plan about our week in Rome")[1] == {
        "what": "our week in Rome", "kind": "docx", "title": "Trip plan"}
    assert document_said("save that as a word doc")[1] == {"from_last_reply": True, "kind": "docx", "title": ""}
    assert document_said("put that in a spreadsheet called Bills")[1] == {
        "from_last_reply": True, "kind": "xlsx", "title": "Bills"}
    assert document_said("what documents have you made?") == ("my_documents", {})


@pytest.mark.parametrize("said", [
    "make a document scanner app", "build me a spreadsheet viewer website", "make a packing list", "write a poem",
    "write an email to my landlord", "make me a cover letter generator app", "what does my lease say about pets?",
    "make a pdf reader", "open documents", "save that", "make a letter guessing game", "remind me to write a letter",
    "how do I make a Word doc?", "make a note that the document is due Friday", "put the kettle on",
])
def test_things_that_are_not_asking_for_a_document(said):
    assert document_said(said) is None


def test_phrases_about_one_already_made():
    assert document_named_said("add sunscreen and a hat to the packing list doc") == (
        "change_document", "packing list doc", {"change": "Add this: sunscreen and a hat"})
    assert document_named_said("make the landlord letter more formal") == (
        "change_document", "landlord letter", {"change": "Make it more formal"})
    assert document_named_said("change the landlord letter so it says Tuesday") == (
        "change_document", "landlord letter", {"change": "it says Tuesday"})
    assert document_named_said("undo the last change to the landlord letter")[:2] == ("undo_document_change", "landlord letter")
    assert document_named_said("save the landlord letter as a pdf") == ("convert_document", "landlord letter", {"kind": "pdf"})
    assert document_named_said("open my bills spreadsheet") == ("open_document", "bills spreadsheet", {"show": False})
    assert document_named_said("add butter to my grocery list") is None
    assert document_named_said("open the fridge") is None


async def test_only_taken_when_there_is_one_by_that_name(desk):
    writer = desk()
    assert await document_match("open the landlord letter", writer) is None
    made = await writer.create("x", title="Letter to landlord", exact=True)
    assert await document_match("open the landlord letter", writer) == (
        "open_document", {"document": "Letter to landlord", "show": False})
    assert await document_match("delete the landlord letter", writer) == ("delete_file", {"path": made["path"]})
    assert await document_match("open the tax letter from 2019", writer) is None
    assert await document_match("open the document", writer) is not None


class Talk:
    def __init__(self, last):
        self.last = last

    async def _last_reply(self, conversation):
        return self.last


@pytest.fixture
def tools(registry, everything_granted):
    writer_tools.register(registry)

    def use(writer, last=""):
        registry.context._services["document_writer"] = writer
        registry.context._services["orchestrator"] = Talk(last)
        return registry

    return use


async def test_the_answer_says_where_it_is_and_what_to_fill_in(tools, desk, home):
    registry = tools(desk(LETTER))
    result = await registry.dispatch("create_document", {"what": "a letter to my landlord"})
    assert result.ok and "Letter to landlord.docx" in result.message and str(home) in result.message
    assert "fill in: landlord's name" in result.message
    from backend.ai.orchestrator import safe_links

    assert safe_links(result.meta["links"])[0]["url"] == f"/api/documents/made/{result.data['id']}/file"
    assert safe_links([{"label": "x", "url": "/api/documents/made/../../settings/file"},
                       {"label": "x", "url": "/api/security/unlock"}]) == []


async def test_saving_the_last_answer_and_then_as_a_pdf(tools, desk, home, monkeypatch):
    monkeypatch.setattr(formats, "to_pdf", lambda blocks, title="": b"%PDF " + formats.markdown_of(blocks).encode())
    writer = desk()
    registry = tools(writer, "# Pasta\n\n1. Boil water\n2. Add pasta")
    saved = await registry.dispatch("create_document", {"from_last_reply": True, "kind": "docx"})
    assert saved.ok and (home / "Pasta.docx").is_file()
    registry = tools(writer, saved.message)
    again = await registry.dispatch("create_document", {"from_last_reply": True, "kind": "pdf"})
    assert again.ok and b"Boil water" in (home / "Pasta.pdf").read_bytes() and (home / "Pasta.docx").is_file()
    empty = await tools(writer, "").dispatch("create_document", {"from_last_reply": True})
    assert not empty.ok and "no answer of mine" in empty.message


async def test_opening_one(tools, desk, monkeypatch):
    opened = []
    monkeypatch.setattr("backend.ai.tools.browser_data_tools._open_file", lambda path, show: opened.append((path, show)))
    registry = tools(desk())
    nothing = await registry.dispatch("open_document", {})
    assert not nothing.ok and "any documents yet" in nothing.message
    await registry.dispatch("create_document", {"what": "hello", "title": "Note", "exact": True})
    result = await registry.dispatch("open_document", {"document": "note"})
    assert result.ok and opened[0][0].endswith("Note.docx") and opened[0][1] is False


# ===========================================================================
# the Documents screen
# ===========================================================================
async def test_allowing_a_folder_takes_a_yes_at_the_pc(settings, db, settings_store, home, monkeypatch, audit):
    from fastapi import HTTPException

    from backend.api import document_routes as routes

    files = FileService(settings)
    index = DocumentIndex(db, files, None, settings_store)
    services = {"documents": index, "audit": audit}
    monkeypatch.setattr(routes, "container", type("C", (), {"get": staticmethod(services.get)}))

    at_pc = False
    monkeypatch.setattr(routes, "at_the_pc", lambda request: at_pc)
    with pytest.raises(HTTPException) as refused:
        await routes.add_folder(routes.Folder(path=str(home), allow=True), None, {})
    assert refused.value.status_code == 403 and "at the PC" in refused.value.detail
    at_pc = True
    with pytest.raises(HTTPException) as asked:
        await routes.add_folder(routes.Folder(path=str(home)), None, {})
    assert asked.value.status_code == 409 and "read the files there" in asked.value.detail
    assert not files.is_allowed(str(home))
    added = await routes.add_folder(routes.Folder(path=str(home), allow=True), None, {})
    assert added["path"] == str(home) and files.is_allowed(str(home))
    shown = await routes.overview({})
    assert shown["folders"][0]["allowed_here"] is True
    for task in list(index._running.values()):
        await task


def test_a_pdf_is_only_used_once_it_is_whole(tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    steps = [b"", b"%PDF-1.4 half", b"%PDF-1.4 whole\n%%EOF\n"]

    def tick(_):
        if steps:
            path.write_bytes(steps.pop(0))

    monkeypatch.setattr(formats.time, "sleep", tick)
    assert formats._printed(path).endswith(b"%%EOF\n")
    path.unlink()
    assert formats._printed(path, seconds=0) == b""


def test_boxes_to_tick_are_boxes(tmp_path):
    import docx

    text = "# Pack\n\n- [ ] Tent\n- [x] Stove\n- Plain"
    path = tmp_path / "a.docx"
    path.write_bytes(formats.build("docx", text))
    assert [(p.style.name, p.text) for p in docx.Document(str(path)).paragraphs][1:] == [
        ("List", "☐ Tent"), ("List", "☑ Stove"), ("List Bullet", "Plain")]
    assert formats.read(path) == "# Pack\n\n- ☐ Tent\n- ☑ Stove\n- Plain"


async def test_found_by_what_was_asked_for_too(desk):
    writer = desk(LETTER.replace("Letter to landlord", "Heating repair request"))
    await writer.create("a letter to my landlord about the broken heating")
    await writer.create("x", title="Letter to the bank", exact=True)
    assert (await writer.find("the landlord letter"))["title"] == "Heating repair request"
    assert (await writer.find("the bank letter"))["title"] == "Letter to the bank"
