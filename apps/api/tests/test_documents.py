import json
import subprocess
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from shutil import which
from unittest.mock import Mock
from uuid import UUID, uuid4
from zipfile import ZipFile

import pymupdf
import pytest
from docx import Document
from openpyxl import load_workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_files_api import upload

from app.api.v1.files import preview_html
from app.db.models import File
from app.services import document_worker, documents
from app.services.documents import (
    OFFICE_MIMES,
    DocumentError,
    DocumentRequest,
    index_document,
    run_document,
)


@pytest.mark.parametrize(("kind", "data", "change"), [
    ("docx", {"text": "Original"}, {"find": "Original", "text": "Revised"}),
    ("pptx", {"slides": [{"title": "Original", "body": "Slide body"}]}, {"find": "Original", "text": "Revised"}),
    ("xlsx", {"rows": [["Original"]]}, {"cells": [{"sheet": "", "cell": "A1", "value": "Revised"}]}),
])
def test_office_round_trip_keeps_original(kind, data, change):
    original = run_document({"operation": "create", "format": kind, **data}, [])
    modified = run_document({"operation": "edit", "format": kind, **change}, [(kind, original)])
    assert "Original" in index_document(original, OFFICE_MIMES[kind])[0]
    assert "Revised" in index_document(modified, OFFICE_MIMES[kind])[0]


def test_pptx_background_request_requires_one_deck_and_unique_page_assignments():
    image_id = uuid4()
    options = {"operation": "edit", "filename": "slides.pptx", "source_ids": [uuid4()]}
    assert DocumentRequest(**options, backgrounds=[{"image_id": image_id}]).backgrounds[0].overlay == "light"
    styled = DocumentRequest(
        **options, style={"density": "compact"}, backgrounds=[{"image_id": image_id, "slide_number": 3}],
    )
    assert styled.backgrounds[0].pages == [3]
    assert DocumentRequest(**options, backgrounds=[{"image_id": image_id, "pages": [0, 501]}])
    assert DocumentRequest(**options, style={}).style is not None
    with pytest.raises(ValueError, match="single source PPTX"):
        DocumentRequest(**(options | {"source_ids": []}), backgrounds=[{"image_id": image_id}])
    with pytest.raises(ValueError, match="at most one background"):
        DocumentRequest(**options, backgrounds=[{"image_id": image_id, "pages": [2, 2]}])
    with pytest.raises(ValueError, match="at most one background"):
        DocumentRequest(**options, backgrounds=[{"image_id": image_id}, {"image_id": uuid4()}])


def test_document_sandbox_stages_sources_with_original_names(monkeypatch):
    captured = {}

    def fake_run(command, *, input, **kwargs):
        work = Path(command[command.index("/work") - 1])
        output = Path(command[command.index("--bind") + 1])
        captured["image"] = (work / "inputs/01/hero image (1).jpg").read_bytes()
        captured["second_image"] = (work / "inputs/02/hero image (1).jpg").read_bytes()
        captured["job"] = json.loads(input)
        output.write_bytes(b"result")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(documents.subprocess, "run", fake_run)
    result = documents.run_isolated(
        {
            "operation": "edit", "format": "pptx", "backgrounds": [{"source_index": 1}, {"source_index": 2}],
            "source_filenames": ["deck.pptx", "hero image (1).jpg", "hero image (1).jpg"],
        },
        [("pptx", b"deck"), ("jpg", b"image"), ("jpg", b"second")],
        1024,
    )
    assert result == b"result"
    assert captured["image"] == b"image"
    assert captured["second_image"] == b"second"
    assert captured["job"]["source_filenames"] == ["deck.pptx", "hero image (1).jpg", "hero image (1).jpg"]


def test_pptx_semantic_layouts_keep_legacy_content_and_paginate():
    long_heading = "Heading" + "W" * 103 + "End"
    left_body = "\n".join(f"Left point {index:02d}" for index in range(19))
    highlighted = "\n".join(f"Key point {index:02d}" for index in range(9))
    request = DocumentRequest(operation="create", filename="layouts.pptx", slides=[
        {"title": "Legacy title", "body": "Legacy body"},
        {"title": "Compare", "layout": "two_columns", "body": "A brief introduction.", "sections": [
            {"title": long_heading, "body": left_body}, {"title": "Right", "body": "Right point"},
        ]},
        {"title": "Cards", "layout": "cards", "sections": [
            {"title": title, "body": f"{title} detail"} for title in ("Alpha", "Beta", "Gamma")
        ]},
        {"title": "Highlight", "layout": "highlight", "body": highlighted},
    ])
    job = request.model_dump(mode="json", exclude_defaults=True) | {"operation": "create", "format": "pptx"}
    deck = Presentation(BytesIO(run_document(job, [])))
    assert [slide.shapes.title.text for slide in deck.slides] == [
        "Legacy title", "Compare", "Compare", "Compare", "Compare", "Cards", "Highlight", "Highlight",
    ]
    assert deck.slides[0].placeholders[1].text == "Legacy body"
    assert deck.slides[1].placeholders[1].text == "A brief introduction."
    comparison_pages = [
        [shape.text for shape in deck.slides[index].shapes if shape.has_text_frame and shape.text]
        for index in (2, 3, 4)
    ]
    assert comparison_pages[0][-2:] == ["Right", "Right point"]
    assert [len(page) for page in comparison_pages[1:]] == [3, 3]
    column_lines = [line for page in comparison_pages for line in page[2].splitlines()]
    assert [line for line in column_lines if line.startswith("Left point")] == left_body.splitlines()
    heading_overflow = [line for line in column_lines if not line.startswith("Left point")]
    assert "".join("".join([comparison_pages[0][1], *heading_overflow]).split()) == long_heading
    card_shapes = list(deck.slides[5].shapes)
    assert [card_shapes[index].text for index in (2, 5, 8)] == ["Alpha", "Beta", "Gamma"]
    assert card_shapes[2].left < card_shapes[5].left < card_shapes[8].left
    assert "\n".join(deck.slides[index].placeholders[1].text for index in (6, 7)) == highlighted
    assert deck.slides[6].placeholders[1].text_frame.paragraphs[0].font.size.pt == 30

    with pytest.raises(ValueError, match="requires two sections"):
        DocumentRequest(operation="create", filename="invalid.pptx", slides=[
            {"title": "Invalid comparison", "layout": "two_columns"},
        ])


@pytest.mark.parametrize(("language", "cjk"), [("chi_sim", "SC"), ("chi_tra", "TC")])
def test_pptx_semantic_layouts_render_complete_text_in_bounds_and_with_contrast(tmp_path, language, cjk):
    converter = which("libreoffice") or which("soffice")
    if not converter:
        pytest.skip("LibreOffice is required for rendered slide checks.")

    bilingual = "Overview \u5317\u6781\u5ce1\u6e7e"
    long_body = "\n".join(f"Item {index:02d} {bilingual}" for index in range(17))
    slides = [
        {"title": f"Comparison {bilingual}", "layout": "two_columns", "sections": [
            {"title": bilingual, "body": long_body}, {"title": "Other side", "body": "Right-hand text"},
        ]},
        {"title": "Cards", "layout": "cards", "sections": [
            {"title": f"Card {index}", "body": bilingual} for index in range(3)
        ]},
        {"title": "Highlight", "layout": "highlight", "body": bilingual},
    ]
    original = run_document({
        "operation": "create", "format": "pptx", "slides": slides, "language": language, "style": {"accent": "teal"},
    }, [])
    first_deck = Presentation(BytesIO(original))
    assert str(first_deck.slides[-1].background.fill.fore_color.rgb) == "EDF6F3"
    title = first_deck.slides[0].shapes.title
    assert title.text_frame.paragraphs[0].font.name == "Liberation Sans"
    assert title._element.xpath(".//a:defRPr/a:ea/@typeface") == [f"Noto Sans CJK {cjk}"]
    photo = Image.new("RGB", (320, 180), "white")
    ImageDraw.Draw(photo).rectangle((0, 0, 159, 179), fill="black")
    image_data = BytesIO()
    photo.save(image_data, "PNG")
    edited = run_document({
        "operation": "edit", "format": "pptx",
        "backgrounds": [{"source_index": 1, "overlay": "light", "pages": [4]}],
    }, [("pptx", original), ("png", image_data.getvalue())])
    deck = Presentation(BytesIO(edited))
    assert len(deck.slides) == 4
    shape_text = [
        shape.text for slide in list(deck.slides)[:2] for shape in slide.shapes if shape.has_text_frame and shape.text
    ]
    comparison_body = "\n".join(text for text in shape_text if text.startswith("Item"))
    assert comparison_body == long_body

    source = tmp_path / "layouts.pptx"
    source.write_bytes(edited)
    subprocess.run(
        [converter, f"-env:UserInstallation={(tmp_path / 'profile').as_uri()}",
         "--headless", "--convert-to", "pdf", "--outdir", str(tmp_path), str(source)],
        check=True, capture_output=True, timeout=25,
    )
    with pymupdf.open(source.with_suffix(".pdf")) as rendered:
        assert len(rendered) == len(deck.slides)
        rendered_fonts = {
            span["font"].lower().replace("-", "") for block in rendered[0].get_text("dict")["blocks"]
            for line in block.get("lines", []) for span in line["spans"]
        }
        assert any(font.startswith("liberationsans") for font in rendered_fonts), rendered_fonts
        assert any(font.startswith(f"notosanscjk{cjk.lower()}") for font in rendered_fonts), rendered_fonts
        for page, slide in zip(rendered, deck.slides, strict=True):
            page_text = []
            for shape in slide.shapes:
                if not shape.has_text_frame or not shape.text.strip():
                    continue
                left, top, width, height = (value.pt for value in (shape.left, shape.top, shape.width, shape.height))
                bounds = pymupdf.Rect(left - 2, top - 8, left + width + 2, top + height + 3)
                assert page.rect.contains(bounds)
                assert "".join(page.get_textbox(bounds).split()) == "".join(shape.text.split())
                page_text.append(shape.text)
            assert "".join(page.get_text().split()) == "".join("".join(page_text).split())

        page = rendered[-1]
        raster = page.get_pixmap(alpha=False)
        outer_background = raster.pixel(20, 20)
        assert all(55 < channel < 75 for channel in outer_background)
        assert min(raster.pixel(raster.width - 20, 20)) > 245
        highlight = deck.slides[-1].placeholders[1]
        sample_y = round(highlight.top.pt + 25)
        shaded_background = raster.pixel(385, sample_y)
        assert min(shaded_background) > max(outer_background) + 70
        # Sample between the accent bar and the text box, across the feathered edge.
        edge_x = round(highlight.left.pt)
        outer_gradient = raster.pixel(edge_x - 11, sample_y)
        inner_gradient = raster.pixel(edge_x - 5, sample_y)
        assert max(outer_background) < min(outer_gradient) < min(inner_gradient) < min(shaded_background)
        text_rect = pymupdf.Rect(highlight.left.pt, highlight.top.pt, 400, highlight.top.pt + 45)
        text_raster = page.get_pixmap(clip=text_rect, alpha=False)
        text_image = Image.frombytes("RGB", (text_raster.width, text_raster.height), text_raster.samples)
        foreground = tuple(low for low, _ in text_image.getextrema())
        assert foreground == (38, 52, 66)

        def luminance(pixel):
            values = [((channel / 255 + 0.055) / 1.055) ** 2.4 for channel in pixel]
            return sum(value * weight for value, weight in zip(values, (0.2126, 0.7152, 0.0722), strict=True))

        assert (luminance(shaded_background) + 0.05) / (luminance(foreground) + 0.05) >= 4.5


def test_pptx_background_contrast_uses_solid_neutral_for_mixed_foregrounds():
    pixels = ((0, 255),) * 3
    shade, opacity = document_worker.text_region_matte(pixels, [0.0, 1.0], "light")
    luminance = document_worker.relative_luminance((shade,) * 3)
    assert opacity == 1
    assert min((luminance + 0.05) / 0.05, 1.05 / (luminance + 0.05)) >= 4.5


def test_create_pptx_embeds_distinct_backgrounds_on_last_two_slides():
    sources = []
    for color in ("red", "blue"):
        image = BytesIO()
        Image.new("RGB", (128, 128), color).save(image, "PNG")
        sources.append(("png", image.getvalue()))
    result = run_document({
        "operation": "create", "format": "pptx",
        "slides": [{"title": title, "body": "Readable text"} for title in ("Cover", "Second", "Final")],
        "backgrounds": [
            {"source_index": 0, "pages": [2], "overlay": "light"},
            {"source_index": 1, "pages": [3], "overlay": "light"},
        ],
    }, sources)
    slides = Presentation(BytesIO(result)).slides
    xpath = "./p:cSld/p:bg/p:bgPr/a:blipFill/a:blip"
    assert not slides[0]._element.xpath(xpath)
    for index, channel in ((1, 0), (2, 2)):
        slide = slides[index]
        assert slide.shapes.title.text == ("Second" if index == 1 else "Final")
        blip, = slide._element.xpath(xpath)
        image = Image.open(BytesIO(slide.part.related_part(blip.rEmbed).blob)).convert("RGB")
        pixel = image.getpixel((0, 0))
        assert pixel[channel] > pixel[2 - channel]


def test_pptx_background_crops_and_composites_under_existing_shapes():
    original = Presentation()
    for color in ("101010", "FFFFFF", "101010"):
        slide = original.slides.add_slide(original.slide_layouts[6])
        shape = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(5), Inches(1))
        shape.text = "Original"
        font = shape.text_frame.paragraphs[0].runs[0].font
        font.color.rgb = RGBColor.from_string(color)
        font.size = Pt(42)
    source = BytesIO()
    original.save(source)

    wide = Image.new("RGB", (320, 100), "red")
    drawing = ImageDraw.Draw(wide)
    drawing.rectangle((0, 0, 79, 99), fill="blue")
    drawing.rectangle((240, 0, 319, 99), fill="blue")
    red, blue = BytesIO(), BytesIO()
    wide.save(red, "PNG")
    Image.new("RGB", (120, 220), "blue").save(blue, "JPEG")
    inputs = [("pptx", source.getvalue()), ("png", red.getvalue()), ("jpg", blue.getvalue())]
    job = {
        "format": "pptx", "operation": "edit", "find": "Original", "text": "Updated",
        "backgrounds": [
            {"source_index": 1, "overlay": "light", "pages": []},
            {"source_index": 2, "overlay": "dark", "pages": [2]},
        ],
    }
    result = run_document(job, inputs)
    edited = Presentation(BytesIO(result))
    assert (edited.slide_width, edited.slide_height) == (original.slide_width, original.slide_height)
    for slide in edited.slides:
        assert len(slide.shapes) == 1 and slide.shapes[0].text == "Updated"
        assert slide._element.xpath("./p:cSld/p:bg/p:bgPr/a:blipFill/a:blip")
    assert original.slides[0].shapes[0].text == "Original"
    fallback = Presentation(BytesIO(run_document(
        job | {
            "style": {"density": "comfortable"},
            "backgrounds": [
                {"source_index": 1, "overlay": "light", "pages": [1]},
                {"source_index": 2, "overlay": "dark", "pages": [0, 2, 4]},
            ],
        },
        [inputs[0], ("png", b"invalid image"), inputs[2]],
    )))
    assert not fallback.slides[0]._element.xpath("./p:cSld/p:bg/p:bgPr/a:blipFill")
    assert fallback.slides[1]._element.xpath("./p:cSld/p:bg/p:bgPr/a:blipFill")
    paragraph = fallback.slides[0].shapes[0].text_frame.paragraphs[0]
    assert paragraph.runs[0].font.name == document_worker.LATIN_SLIDE_FONT
    assert paragraph.runs[0].font.size == Pt(42)
    assert paragraph.space_after == Pt(3)

    if not (which("libreoffice") or which("soffice")):
        pytest.skip("LibreOffice is required for rendered background checks.")
    preview_job = {"format": "png", "operation": "preview"}
    with ZipFile(BytesIO(run_document(preview_job, [("pptx", result)]))) as preview:
        assert len(preview.namelist()) == 3
        for index in range(3):
            with Image.open(BytesIO(preview.read(f"{index}.png"))) as image:
                rgb = image.convert("RGB")
                left = rgb.getpixel((20, 20))
                right = rgb.getpixel((rgb.width - 20, 20))
                assert left == right
                text_area = rgb.crop((rgb.width // 10, rgb.height // 4, rgb.width // 2, rgb.height // 2))
                if index == 1:
                    assert left[2] in range(180, 202) and max(left[:2]) < 8
                    assert all(high > 240 for _, high in text_area.getextrema())
                else:
                    assert left[0] > 245 and all(55 < channel < 75 for channel in left[1:])
                    assert all(low < 40 for low, _ in text_area.getextrema())


def test_validated_paths_archive_and_output_limits():
    with pytest.raises(ValueError, match="plain filename"):
        DocumentRequest(operation="create", filename="../bad.txt")
    with pytest.raises(DocumentError):
        run_document({"operation": "create", "format": "txt", "text": "A" * 2000}, [], 1024)
    archive = BytesIO()
    with ZipFile(archive, "w") as package:
        package.writestr("../outside.xml", "Invalid")
    with pytest.raises(DocumentError):
        index_document(archive.getvalue(), OFFICE_MIMES["docx"])


def test_html_preview_preserves_layout_without_active_content():
    preview = preview_html(
        '<style>.hero > h1 {color: red} .hero {background: url(https://outside.test/img)}</style>'
        '<section class="hero" id="top" style="padding: 1rem" onclick="alert(1)">'
        '<h1>Page</h1><script>alert(1)</script><a href="https://outside.test">Link</a>'
        '<img src="https://outside.test/img"><meta http-equiv="refresh" content="0"></section>'
    )
    assert '<section class="hero" id="top" style="padding: 1rem">' in preview
    assert ".hero > h1 {color: red}" in preview
    assert "style-src 'sha256-" in preview and "default-src 'none'" in preview
    assert "form-action 'none'" in preview and "base-uri 'none'" in preview
    assert all(token not in preview for token in ("onclick", "alert(1)", "<a ", "<img", "refresh"))


def test_safe_html_preview_and_expired_download(client, migrated_database, file_storage):
    raw = b'<h1 onclick="alert()">Document</h1><script>alert()</script><form action="https://outside.test"></form>'
    response = upload(client, "document.html", raw, "text/html")
    file_id = response.json()["id"]
    file_url = f"/api/v1/files/{file_id}"
    preview = client.get(file_url + "/preview").json()
    assert preview["kind"] == "html" and "<h1>Document</h1>" in preview["text"]
    assert "Content-Security-Policy" in preview["text"]
    assert preview["source"] == raw.decode() and preview["truncated"] is False
    assert all(chunk not in preview["text"] for chunk in ("script", "onclick", "<form", "outside.test"))
    assert client.get(file_url + "/content?download=true").content == raw
    with Session(migrated_database) as session:
        session.get(File, UUID(file_id)).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    assert client.get(file_url + "/content?download=true").status_code == 404
    assert client.get(file_url + "/preview").status_code == 404


def test_pdf_page_generation_merge_split_and_preview():
    job = {"operation": "create", "format": "pdf", "text": "Page content"}
    pdf = run_document(job, [])
    merged = run_document({"operation": "merge", "format": "pdf"}, [("pdf", pdf), ("pdf", pdf)])
    preview = json.loads(run_document({"operation": "preview", "format": "png", "page": 1}, [("pdf", merged)]))
    assert preview["pages"] == 2 and preview["image"].startswith("iVBOR")
    split = run_document({"operation": "split", "format": "pdf", "pages": [2]}, [("pdf", merged)])
    assert len(index_document(split, "application/pdf")[2]) == 1


def test_document_styles_keep_content_and_fit_long_pages():
    style = {"accent": "teal", "density": "compact"}
    docx = run_document({"operation": "create", "format": "docx", "text": "Title\nBody", "style": style}, [])
    document = Document(BytesIO(docx))
    assert [(p.text, p.style.name) for p in document.paragraphs] == [("Title", "Title"), ("Body", "Normal")]
    assert str(document.styles["Title"].font.color.rgb) == "396964"
    xlsx = run_document({"operation": "create", "format": "xlsx", "rows": [["Title"], [False], [0]], "style": style}, [])
    sheet = load_workbook(BytesIO(xlsx)).active
    assert list(sheet.values) == [("Title",), (False,), (0,)]
    assert sheet["A1"].fill.fgColor.rgb.endswith("396964") and sheet.freeze_panes == "A2"
    pptx = run_document({"operation": "create", "format": "pptx", "style": style,
                         "slides": [{"title": "Title", "body": "Body\n" * 22 + "Last"}]}, [])
    deck = Presentation(BytesIO(pptx))
    assert len(deck.slides) == 2 and "Last" in deck.slides[1].placeholders[1].text
    assert str(deck.slides[0].shapes.title.text_frame.paragraphs[0].font.color.rgb) == "396964"
    pdf = run_document({"operation": "create", "format": "pdf", "style": style,
                        "text": "Title\n" + "W" * 5000 + "\nLast"}, [])
    with pymupdf.open(stream=pdf, filetype="pdf") as pages:
        assert len(pages) > 1 and "Last" in pages[-1].get_text()
        for page in pages:
            assert all(block[2] <= page.rect.width - 35 for block in page.get_text("blocks"))


@pytest.mark.parametrize("kind", ["png", "svg"])
def test_chart_generation_applies_style(kind):
    chart = run_document({"operation": "create", "format": kind, "text": "Chart title", "chart": "bar",
                          "points": [["A", 5], ["B", 8]], "style": {"accent": "plum"}}, [])
    assert chart.startswith(b"\x89PNG") if kind == "png" else b"#715670" in chart


def test_generated_html_preserves_custom_styles_in_preview():
    html = run_document({
        "operation": "create", "format": "html",
        "text": '<style>.hero > h1 {color: red}</style><section class="hero"><h1>Title</h1></section>',
        "style": {"accent": "teal", "density": "compact"},
    }, [])
    rendered = preview_html(html.decode("utf-8"))
    assert "#396964" in rendered and "style-src 'sha256-" in rendered
    assert ".hero > h1 {color: red}" in rendered
    assert '<section class="hero"><h1>Title</h1></section>' in rendered


def test_generated_html_and_tabular_preview(client, migrated_database, file_storage):
    html = run_document({"operation": "create", "format": "html", "text": "<h1>Title</h1>",
                         "style": {"accent": "teal", "density": "compact"}}, [])
    assert b"#396964" in html
    file_id = upload(client, "report.html", html, "text/html").json()["id"]
    rendered = client.get(f"/api/v1/files/{file_id}/preview").json()["text"]
    assert "style-src 'sha256-" in rendered and "#396964" in rendered and "<h1>Title</h1>" in rendered

    raw = b'Name,Value\r\n"Alpha, Beta","First\nSecond"\r\n'
    file_id = upload(client, "report.csv", raw, "text/csv").json()["id"]
    root = f"/api/v1/files/{file_id}"
    assert client.get(f"{root}/preview").json() == {
        "kind": "table", "rows": [["Name", "Value"], ["Alpha, Beta", "First\nSecond"]], "truncated": False,
    }
    assert client.get(f"{root}/content?download=true").content == raw

    file_id = upload(client, "report.tsv", b"Name\tValue\n" * 52, "text/tab-separated-values").json()["id"]
    preview = client.get(f"/api/v1/files/{file_id}/preview").json()
    assert preview["truncated"] and preview["rows"] == [["Name", "Value"]] * 50

    file_id = upload(client, "report.json", b'{"name":"Alpha"}', "application/json").json()["id"]
    preview = client.get(f"/api/v1/files/{file_id}/preview").json()
    assert preview == {"kind": "text", "text": '{\n  "name": "Alpha"\n}'}


@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
def test_office_preview_or_download_fallback(client, migrated_database, file_storage, kind):
    data = run_document({"operation": "create", "format": kind, "text": "Title", "rows": [["Title"]],
                         "slides": [{"title": "Title", "body": "Body"}]}, [])
    file_id = upload(client, f"report.{kind}", data, OFFICE_MIMES[kind]).json()["id"]
    root = f"/api/v1/files/{file_id}"
    response = client.get(f"{root}/preview")
    if which("libreoffice") or which("soffice"):
        assert response.status_code == 200
        assert response.json()["kind"] == "pdf" and response.json()["image"].startswith("iVBOR")
    else:
        assert response.status_code == 422 and response.json()["error"]["code"] == "office_preview_unavailable"
    assert client.get(f"{root}/content?download=true").content == data


def test_office_conversion_renders_the_requested_page(monkeypatch, tmp_path):
    source = tmp_path / "report.docx"
    target = tmp_path / "preview"

    def convert(command, **kwargs):
        assert "--headless" in command and kwargs["timeout"] == 15
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((30, 30), "First")
            pdf.new_page().insert_text((60, 60), "Second")
            pdf.save(f"{command[command.index('--outdir') + 1]}/report.pdf")

    monkeypatch.setattr(document_worker.shutil, "which", lambda _: "/usr/bin/libreoffice")
    monkeypatch.setattr(document_worker.subprocess, "run", convert)
    document_worker.render_office(source, target, 0)
    first = json.loads(target.read_text())
    document_worker.render_office(source, target, 1)
    second = json.loads(target.read_text())
    assert first["pages"] == second["pages"] == 2 and first["image"] != second["image"]


def test_office_preview_cache_reuses_pages_and_evicts_least_recently_used(monkeypatch):
    monkeypatch.setattr(documents, "preview_cache", OrderedDict())
    monkeypatch.setattr(documents, "preview_pending", set())
    monkeypatch.setattr(documents, "MAX_PREVIEW_CACHE_BYTES", 4)
    result = BytesIO()
    with ZipFile(result, "w") as archive:
        archive.writestr("0.png", b"A")
        archive.writestr("1.png", b"B")
    convert = Mock(return_value=result.getvalue())
    monkeypatch.setattr(documents, "run_document", convert)
    storage = Mock()
    storage.read_bytes.side_effect = lambda key: key.encode()
    first, second, third = (
        File(id=uuid4(), sha256="same-content-hash", storage_key=key)
        for key in ("first", "second", "third")
    )

    assert documents.office_preview(storage, first, "docx", 1) == {"kind": "pdf", "pages": 2, "image": "QQ=="}
    documents.office_preview(storage, second, "docx", 1)
    assert documents.office_preview(storage, first, "docx", 2) == {"kind": "pdf", "pages": 2, "image": "Qg=="}
    assert convert.call_count == 2

    documents.office_preview(storage, third, "docx", 1)
    documents.office_preview(storage, first, "docx", 1)
    assert convert.call_count == 3
    documents.office_preview(storage, second, "docx", 1)
    assert [call.args[1] for call in convert.call_args_list] == [
        [("docx", b"first")], [("docx", b"second")], [("docx", b"third")], [("docx", b"second")],
    ]


def test_supported_office_uploads(client, migrated_database, file_storage):
    for kind in ("pptx", "xlsx"):
        data = run_document({
            "operation": "create", "format": kind, "slides": [{"title": "Title", "body": "Body"}], "rows": [["Cell"]],
        }, [])
        response = upload(client, f"upload.{kind}", data, OFFICE_MIMES[kind])
        assert response.status_code == 201
    with Session(migrated_database) as session:
        files = session.scalars(select(File).order_by(File.original_name)).all()
        assert [file.extracted_text_status for file in files] == ["complete", "complete"]
