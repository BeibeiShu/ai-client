"""Run document operations in an isolated, short-lived process."""

import csv
import json
import os
import re
import resource
import shutil
import subprocess
import sys
from contextlib import ExitStack
from io import BytesIO
from itertools import chain, islice
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from textwrap import wrap
from typing import NamedTuple
from unicodedata import category, east_asian_width
from zipfile import ZipFile

OFFICE_FORMATS = {"docx", "pptx", "xlsx"}
MAX_PAGES = 500
MAX_TEXT = 250_000
ACCENTS = {"slate": "546475", "blue": "365D7B", "teal": "396964", "plum": "715670"}
INK = "263442"
SURFACE = "F2F5F7"
LATIN_SLIDE_FONT = "Liberation Sans"
MIN_TEXT_CONTRAST = 4.5


class SlidePalette(NamedTuple):
    accent: str
    surface: str
    background: str = "FFFFFF"
    text: str = INK
    on_accent: str = "FFFFFF"


SLIDE_PALETTES = {
    ACCENTS["slate"]: SlidePalette(ACCENTS["slate"], "EFF2F5"),
    ACCENTS["blue"]: SlidePalette(ACCENTS["blue"], SURFACE),
    ACCENTS["teal"]: SlidePalette(ACCENTS["teal"], "EDF6F3"),
    ACCENTS["plum"]: SlidePalette(ACCENTS["plum"], "F6EFF5"),
}


def document_style(job):
    style = job.get("style") or {}
    return ACCENTS[style.get("accent", "blue")], style.get("density") == "compact"


HTML_STYLE = re.compile(r"<!-- aiclient-style:(slate|blue|teal|plum):(compact|comfortable) -->\n")


def html_stylesheet(accent, density):
    color, compact = document_style({"style": {"accent": accent, "density": density}})
    padding = "1.25rem" if compact else "2.5rem"
    leading = "1.45" if compact else "1.65"
    return f"""
body {{box-sizing:border-box;max-width:56rem;margin:auto;padding:{padding};
       color:#{INK};background:white;font:1rem/{leading} system-ui,sans-serif;overflow-wrap:anywhere}}
h1,h2,h3,h4,h5,h6 {{color:#{color};line-height:1.2;margin:1.4em 0 .45em}}
h1:first-child {{margin-top:0}} h1 {{font-size:2rem}} h2 {{font-size:1.45rem}}
pre,blockquote {{background:#{SURFACE};padding:.75em 1em;margin-inline:0}}
pre {{white-space:pre-wrap}} img,svg {{max-width:100%;height:auto}}
table {{width:100%;border-collapse:collapse;table-layout:fixed}}
th,td {{padding:.45em .65em;border:1px solid #D9E0E5;text-align:start}}
th {{background:#{color};color:white}} tr:nth-child(even) {{background:#{SURFACE}}}
"""


def html_document(job):
    style = job.get("style") or {}
    accent, density = style.get("accent", "blue"), style.get("density", "comfortable")
    text = job["text"]
    position = re.match(
        r"\s*(?:<!doctype html\s*>\s*)?(?:<html\b[^>]*>\s*)?(?:<head\b[^>]*>)?", text, re.IGNORECASE,
    ).end()
    prefix = text[:position]
    if not prefix.lstrip().lower().startswith("<!doctype"):
        prefix = "<!doctype html>\n" + prefix
    return (
        f"<!-- aiclient-style:{accent}:{density} -->\n"
        f'{prefix}<meta charset="utf-8"><style>{html_stylesheet(accent, density)}</style>\n{text[position:]}'
    )


def validate_archive(path):
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 5000 or sum(entry.file_size for entry in entries) > 100 * 1024**2:
            raise ValueError("The document exceeds the decompression limit.")
        for entry in entries:
            name = PurePosixPath(entry.filename)
            if name.is_absolute() or ".." in name.parts or entry.flag_bits & 1:
                raise ValueError("The document contains an unsupported archive entry.")


def paragraphs(document):
    blocks = list(document.paragraphs)
    for table in document.tables:
        for row in table.rows:
            blocks.extend(paragraph for cell in row.cells for paragraph in cell.paragraphs)
    return blocks


def replace_paragraphs(blocks, find, replacement):
    for block in blocks:
        if find not in block.text:
            continue
        if any(find in run.text for run in block.runs):
            for run in block.runs:
                run.text = run.text.replace(find, replacement)
        else:
            block.text = block.text.replace(find, replacement)


def word(job, source, target):
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor

    document = Document(str(source)) if source else Document()
    if job["operation"] == "edit":
        replace_paragraphs(paragraphs(document), job["find"], job["text"])
    else:
        accent, compact = document_style(job)
        for name, size, color in (("Normal", 11, INK), ("Title", 24, accent)):
            style = document.styles[name]
            style.font.size = Pt(size)
            style.font.color.rgb = RGBColor.from_string(color)
            style.paragraph_format.line_spacing = 1.1 if compact else 1.25
            style.paragraph_format.space_after = Pt((6 if compact else 12) if name == "Title" else (3 if compact else 6))
        margin = Inches(0.7 if compact else 0.9)
        section = document.sections[0]
        section.top_margin = section.bottom_margin = section.left_margin = section.right_margin = margin
        title_pending = True
        for line in job["text"].splitlines():
            title = title_pending and bool(line.strip())
            document.add_paragraph(line, style="Title" if title else "Normal")
            title_pending = title_pending and not title
    document.save(str(target))


def slide_text_lines(text, width, font_size):
    # Budget in ems with extra room for font substitution in Office viewers.
    capacity = width * 0.93 / font_size
    for source_line in text.splitlines():
        line = source_line.expandtabs(4)
        start = last_space = 0
        used = space_width = 0.0
        for index, character in enumerate(line):
            if category(character) in {"Mn", "Me", "Cf"}:
                advance = 0
            elif character.isspace():
                advance = 0.5
            elif east_asian_width(character) in {"W", "F", "A"} or character in "MW@%":
                advance = 1.1
            else:
                advance = 0.85
            if used + advance > capacity:
                if last_space > start and space_width >= capacity * 0.65:
                    yield line[start:last_space]
                    start = last_space
                    used -= space_width
                else:
                    yield line[start:index]
                    start = index
                    used = 0
            used += advance
            if character.isspace():
                last_space = index + 1
                space_width = used
        yield line[start:]


def new_deck_slide(deck, layout_index, background):
    from pptx.dml.color import RGBColor

    if len(deck.slides) >= MAX_PAGES:
        raise ValueError("The presentation exceeds the slide limit.")
    slide = deck.slides.add_slide(deck.slide_layouts[layout_index])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(background)
    return slide


def set_slide_text(shape, text, size, spacing, color, east_asian, *, bold=False, left_aligned=False):
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Pt

    frame = shape.text_frame
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.text = text
    for paragraph in frame.paragraphs:
        paragraph._p.get_or_add_pPr().append(OxmlElement("a:buNone"))
        if left_aligned:
            paragraph.alignment = PP_ALIGN.LEFT
        paragraph.space_before = paragraph.space_after = Pt(0)
        font = paragraph.font
        font.name = LATIN_SLIDE_FONT
        font.size = Pt(size)
        font.bold = bold
        font.color.rgb = RGBColor.from_string(color)
        typeface = OxmlElement("a:ea")
        typeface.set("typeface", east_asian)
        paragraph._p.get_or_add_pPr().get_or_add_defRPr().append(typeface)
        paragraph.line_spacing = Pt(spacing)


def add_slide_panel(slide, bounds, color):
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt

    panel = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Pt(value) for value in bounds))
    panel.fill.solid()
    panel.fill.fore_color.rgb = RGBColor.from_string(color)
    panel.line.fill.background()


def add_section_slides(deck, item, palette, compact, east_asian):
    from pptx.util import Pt

    cards = item["layout"] == "cards"
    margin = 46 if compact else 60
    gap, padding = (20, 18) if cards else (30, 0)
    title_size, title_spacing = 32, 39
    section_size = 20 if cards else 22
    body_size = 16 if cards else 17
    body_spacing = body_size + (4 if compact else 6)
    width = deck.slide_width.pt - 2 * margin
    title_lines = list(slide_text_lines(item["title"], width, title_size))
    heading = "\n".join(title_lines[:3])
    intro = "\n".join([*title_lines[3:], item.get("body", "")])
    if intro.strip():
        add_deck_slide(deck, {"title": heading, "body": intro}, palette, compact, east_asian)

    title_height = max(1, min(len(title_lines), 3)) * title_spacing + 6
    panel_top = margin + title_height + 16
    panel_height = deck.slide_height.pt - margin - panel_top
    count = len(item["sections"])
    panel_width = (width - gap * (count - 1)) / count
    text_width = panel_width - 2 * padding
    section_spacing = section_size + 5
    heading_height = 2 * section_spacing + 6
    heading_top = panel_top + padding + (0 if cards else 6)
    body_top = heading_top + heading_height + 12
    body_height = panel_top + panel_height - padding - body_top
    line_limit = (10 if cards else 12) + (2 if compact else 0)
    capacity = min(line_limit, int((body_height - 8) // body_spacing))
    headings, section_lines = [], []
    for section in item["sections"]:
        lines = list(slide_text_lines(section["title"], text_width, section_size))
        headings.append("\n".join(lines[:2]))
        section_lines.append(chain(lines[2:], slide_text_lines(section["body"], text_width, body_size)))

    first_page = True
    while True:
        bodies = [list(islice(lines, capacity)) for lines in section_lines]
        if not first_page and not any(bodies):
            break
        slide = new_deck_slide(deck, 5, palette.background)
        title = slide.shapes.title
        title.left, title.top, title.width, title.height = (Pt(value) for value in (margin, margin, width, title_height))
        set_slide_text(title, heading, title_size, title_spacing, palette.accent, east_asian, bold=True, left_aligned=True)
        for index, (section_heading, lines) in enumerate(zip(headings, bodies, strict=True)):
            if not first_page and not lines:
                continue
            x = margin + index * (panel_width + gap)
            if cards:
                add_slide_panel(slide, (x, panel_top, panel_width, panel_height), palette.surface)
            else:
                add_slide_panel(slide, (x, panel_top, panel_width, 2), palette.accent)
            for text, y, height, size, spacing, color, bold in (
                (section_heading, heading_top, heading_height, section_size, section_spacing, palette.accent, True),
                ("\n".join(lines), body_top, body_height, body_size, body_spacing, palette.text, False),
            ):
                box = slide.shapes.add_textbox(
                    Pt(x + padding), Pt(y), Pt(text_width), Pt(height),
                )
                set_slide_text(box, text, size, spacing, color, east_asian, bold=bold, left_aligned=True)
        first_page = False


def add_deck_slide(deck, item, palette, compact, east_asian):
    from pptx.util import Pt

    # Sizes and positions are in points on the widescreen canvas.
    margin = 40 if compact else 54
    layout = item.get("layout", "content")
    if layout in {"two_columns", "cards"}:
        add_section_slides(deck, item, palette, compact, east_asian)
        return
    if layout == "cover":
        margin += 28
        top, title_size, body_size = 115, 38, 20
        background, title_color, body_color = palette.accent, palette.on_accent, palette.on_accent
    elif layout == "summary":
        margin += 14
        top, title_size, body_size = margin, 32, 18
        background, title_color, body_color = palette.surface, palette.accent, palette.text
    elif layout == "highlight":
        margin += 54
        top, title_size, body_size = 72, 28, 30
        background, title_color, body_color = palette.surface, palette.accent, palette.text
    else:
        top, title_size, body_size = margin, 30, 16
        background, title_color, body_color = palette.background, palette.accent, palette.text

    width = deck.slide_width.pt - 2 * margin
    title_spacing = title_size + 7
    body_spacing = body_size + (4 if compact else 6)
    title_lines = list(slide_text_lines(item["title"], width, title_size))
    heading = "\n".join(title_lines[:3])
    title_height = max(1, min(len(title_lines), 3)) * title_spacing + 6
    body_top = top + title_height + 18
    body_height = deck.slide_height.pt - margin - body_top
    capacity = int((body_height - 8) // body_spacing)
    if layout == "highlight":
        capacity = min(capacity, 7 if compact else 6)
    lines = chain(title_lines[3:], slide_text_lines(item.get("body", ""), width, body_size))
    page = list(islice(lines, capacity))

    while True:
        slide = new_deck_slide(deck, 1, background)
        if layout == "highlight":
            add_slide_panel(slide, (margin - 18, body_top, 4, body_height), palette.accent)
        for shape, text, y, height, size, spacing, color, bold in (
            (slide.shapes.title, heading, top, title_height, title_size, title_spacing, title_color, True),
            (slide.placeholders[1], "\n".join(page), body_top, body_height, body_size, body_spacing, body_color, False),
        ):
            shape.left, shape.top, shape.width, shape.height = Pt(margin), Pt(y), Pt(width), Pt(height)
            set_slide_text(shape, text, size, spacing, color, east_asian, bold=bold, left_aligned=layout == "highlight")
        page = list(islice(lines, capacity))
        if not page:
            break


def background_image(source, size, overlay):
    from PIL import Image, ImageOps

    expected = {".jpg": "JPEG", ".png": "PNG", ".webp": "WEBP"}[source.suffix]
    with Image.open(source, formats=[expected]) as image:
        if image.width * image.height > 25_000_000 or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Slide backgrounds must be static images within the pixel limit.")
        cropped = ImageOps.fit(ImageOps.exif_transpose(image).convert("RGBA"), size, Image.Resampling.LANCZOS)
    color = (0, 0, 0) if overlay == "dark" else (255, 255, 255)
    matte = Image.new("RGBA", size, color + (255,))
    photo = Image.alpha_composite(matte, cropped)
    return Image.blend(photo, matte, 0.25).convert("RGB")


def background_text_regions(slide, deck, size, overlay):
    from pptx.enum.text import MSO_ANCHOR

    scale_x, scale_y = size[0] / deck.slide_width, size[1] / deck.slide_height
    default = "FFFFFF" if overlay == "dark" else INK
    regions = []
    for shape in slide.shapes:
        if not shape.has_text_frame or not shape.text.strip():
            continue
        frame = shape.text_frame
        colors = set()
        line_heights = []
        for paragraph in frame.paragraphs:
            parent_color = paragraph._p.xpath("./a:pPr/a:defRPr/a:solidFill/a:srgbClr/@val")
            for run in paragraph.runs:
                if run.text.strip():
                    run_color = run._r.xpath("./a:rPr/a:solidFill/a:srgbClr/@val")
                    colors.add((run_color or parent_color or [default])[0])
            font_size = paragraph._p.xpath("./a:pPr/a:defRPr/@sz")
            spacing = paragraph._p.xpath("./a:pPr/a:lnSpc/a:spcPts/@val")
            if font_size and spacing and frame.vertical_anchor == MSO_ANCHOR.TOP:
                width = (shape.width - frame.margin_left - frame.margin_right) / 12700
                line_count = max(1, sum(1 for _ in slide_text_lines(paragraph.text, width, int(font_size[0]) / 100)))
                line_heights.append(int(spacing[0]) * 127 * line_count)
        height = shape.height
        if len(line_heights) == len(frame.paragraphs):
            height = min(height, frame.margin_top + sum(line_heights) + 12 * 12700)
        bounds = (
            max(0, int(shape.left * scale_x)),
            max(0, int(shape.top * scale_y) - 6),
            min(size[0], round((shape.left + shape.width) * scale_x)),
            min(size[1], round((shape.top + height) * scale_y)),
        )
        if bounds[0] < bounds[2] and bounds[1] < bounds[3]:
            regions.append((bounds, tuple(sorted(colors or {default}))))
    return tuple(regions)


def relative_luminance(rgb):
    linear = [
        channel / 3294.6 if channel <= 10 else ((channel / 255 + 0.055) / 1.055) ** 2.4
        for channel in rgb
    ]
    return sum(channel * weight for channel, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def text_region_matte(extrema, foregrounds, overlay):
    requested = 0 if overlay == "dark" else 255

    def contrast(shade, opacity):
        low, high = [
            relative_luminance(tuple(round(channel * (1 - opacity) + shade * opacity) for channel in channels))
            for channels in zip(*extrema, strict=True)
        ]
        return min(
            (max(nearest, text) + 0.05) / (min(nearest, text) + 0.05)
            for text in foregrounds for nearest in (min(max(text, low), high),)
        )

    for shade in (requested, 255 - requested):
        for opacity in (0.25, 0.45, 0.65, 0.85, 1.0):
            if contrast(shade, opacity) >= MIN_TEXT_CONTRAST + 0.1:
                return shade, opacity
    return max((requested, 255 - requested, 117), key=lambda shade: contrast(shade, 1.0)), 1.0


def shade_background_text(photo, regions, overlay):
    from PIL import Image, ImageDraw

    shaded = photo.copy()
    feather = max(8, min(photo.size) // 32)
    for (left, top, right, bottom), colors in regions:
        bounds = (left, top, right, bottom)
        foregrounds = [relative_luminance(bytes.fromhex(color)) for color in colors]
        shade, opacity = text_region_matte(shaded.crop(bounds).getextrema(), foregrounds, overlay)
        x, y = max(0, left - feather), max(0, top - feather)
        width, height = min(photo.width, right + feather) - x, min(photo.height, bottom + feather) - y
        mask = Image.new("L", (width, height))
        draw = ImageDraw.Draw(mask)
        for distance in range(feather, -1, -1):
            draw.rectangle(
                (left - x - distance, top - y - distance, right - x + distance - 1, bottom - y + distance - 1),
                fill=round(255 * opacity * (1 - distance / feather)),
            )
        shaded.paste((shade,) * 3, (x, y, x + width, y + height), mask)
    output = BytesIO()
    shaded.save(output, "JPEG", quality=90)
    return output.getvalue()


def apply_slide_backgrounds(deck, sources, backgrounds, *, editing=False):
    from PIL import Image
    from pptx.oxml.ns import qn
    from pptx.oxml.xmlchemy import OxmlElement

    by_page = {page: item for item in backgrounds for page in item["pages"]}
    if not editing and (not deck.slides or any(not 1 <= page <= len(deck.slides) for page in by_page)):
        raise ValueError("The requested slide background page is unavailable.")
    default = next((item for item in backgrounds if not item["pages"]), None)
    scale = 1600 / max(deck.slide_width, deck.slide_height)
    size = tuple(max(1, round(length * scale)) for length in (deck.slide_width, deck.slide_height))
    photos, images = {}, {}
    for page, slide in enumerate(deck.slides, 1):
        item = by_page.get(page, default)
        if item is None:
            continue
        overlay = item["overlay"]
        source_key = item["source_index"], overlay
        if source_key not in photos:
            try:
                if not 0 <= source_key[0] < len(sources):
                    raise ValueError("The background source index is unavailable.")
                photos[source_key] = background_image(sources[source_key[0]], size, overlay)
            except (OSError, ValueError, KeyError, Image.DecompressionBombError):
                if not editing:
                    raise
                photos[source_key] = None
        if photos[source_key] is None:
            continue
        regions = background_text_regions(slide, deck, size, overlay)
        key = source_key, regions
        if key not in images:
            images[key] = shade_background_text(photos[source_key], regions, overlay)
        _, relationship = slide.part.get_or_add_image_part(BytesIO(images[key]))
        fill = slide._element.cSld.get_or_add_bgPr().get_or_change_to_blipFill()
        fill[:] = []
        blip = OxmlElement("a:blip")
        blip.set(qn("r:embed"), relationship)
        stretch = OxmlElement("a:stretch")
        stretch.append(OxmlElement("a:fillRect"))
        fill.extend((blip, stretch))


def slides(job, sources, target):
    from pptx import Presentation
    from pptx.util import Inches, Pt

    deck = Presentation(str(sources[0])) if job["operation"] == "edit" else Presentation()
    if job["operation"] == "edit":
        style = job.get("style")
        compact = (style or {}).get("density") == "compact"
        for slide in deck.slides:
            for shape in slide.shapes:
                frames = [shape.text_frame] if shape.has_text_frame else []
                if shape.has_table:
                    frames.extend(cell.text_frame for cell in shape.table.iter_cells())
                for frame in frames:
                    if job.get("find"):
                        replace_paragraphs(frame.paragraphs, job["find"], job["text"])
                    if style is not None:
                        frame.word_wrap = True
                        for paragraph in frame.paragraphs:
                            paragraph.font.name = LATIN_SLIDE_FONT
                            paragraph.space_before = Pt(0)
                            paragraph.space_after = Pt(0 if compact else 3)
                            for run in paragraph.runs:
                                run.font.name = LATIN_SLIDE_FONT
    else:
        deck.slide_width = Inches(40 / 3)
        deck.slide_height = Inches(7.5)
        accent, compact = document_style(job)
        east_asian = "Noto Sans CJK TC" if "chi_tra" in job.get("language", "").split("+") else "Noto Sans CJK SC"
        for item in job["slides"]:
            add_deck_slide(deck, item, SLIDE_PALETTES[accent], compact, east_asian)
    if job.get("backgrounds"):
        apply_slide_backgrounds(deck, sources, job["backgrounds"], editing=job["operation"] == "edit")
    deck.save(str(target))


def spreadsheet(job, source, target):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = load_workbook(source, keep_links=False) if source else Workbook()
    if job["operation"] == "edit":
        for edit in job["cells"]:
            sheet = book[edit["sheet"]] if edit["sheet"] else book.active
            sheet[edit["cell"]] = edit["value"]
    else:
        accent, compact = document_style(job)
        sheet = book.active
        header = Font(bold=True, color="FFFFFF")
        body = Font(color=INK)
        header_fill = PatternFill("solid", fgColor=accent)
        band_fill = PatternFill("solid", fgColor=SURFACE)
        alignment = Alignment(vertical="top", wrap_text=True)
        cap = 28 if compact else 38
        widths = {}
        for number, row in enumerate(job["rows"], 1):
            sheet.append(row)
            for index, value in enumerate(row, 1):
                if value is None:
                    continue
                cell = sheet.cell(number, index)
                cell.font = header if number == 1 else body
                cell.alignment = alignment
                if number == 1 or number % 2 == 0:
                    cell.fill = header_fill if number == 1 else band_fill
                line_width = max(map(len, str(value).splitlines()), default=0)
                widths[index] = min(cap, max(widths.get(index, 12), line_width * 2 + 2))
        for index, width in widths.items():
            sheet.column_dimensions[get_column_letter(index)].width = width
        capacities = {index: max(1, (width - 2) // 2) for index, width in widths.items()}
        for number, row in enumerate(job["rows"], 1):
            lines = 1
            for index, value in enumerate(row, 1):
                if value is not None:
                    capacity = capacities[index]
                    lines = max(lines, sum(
                        max(1, (len(line) + capacity - 1) // capacity) for line in str(value).split("\n")
                    ))
            sheet.row_dimensions[number].height = min(400, lines * 15 + (3 if compact else 8))
        if job["rows"]:
            sheet.freeze_panes = "A2"
    book.save(target)


def compose_pdf(result, job, pymupdf):
    accent, compact = document_style(job)
    accent_color = pymupdf.sRGB_to_pdf(int(accent, 16))
    ink_color = pymupdf.sRGB_to_pdf(int(INK, 16))
    font_name = "china-s"
    margin = 44 if compact else 58
    page = result.new_page()
    y = margin
    title_pending = True
    for line in job["text"].splitlines():
        title = title_pending and bool(line.strip())
        title_pending = title_pending and not title
        size = 23 if title else 11
        leading = size + (3 if compact else 6)
        # The built-in CJK PDF font uses one em of width per character.
        columns = int((page.rect.width - 2 * margin) / size)
        line = line.expandtabs(4)
        for start in range(0, len(line) or 1, columns):
            if y + leading > page.rect.height - margin:
                if len(result) >= MAX_PAGES:
                    raise ValueError("The PDF exceeds the page limit.")
                page = result.new_page()
                y = margin
            if line:
                page.insert_text((margin, y + size), line[start:start + columns], fontsize=size, fontname=font_name,
                                 color=accent_color if title else ink_color)
            y += leading
        if title:
            y += 5 if compact else 10


def pdf(job, sources, target):
    import pymupdf

    with ExitStack() as stack:
        inputs = [stack.enter_context(pymupdf.open(path, filetype="pdf")) for path in sources]
        if any(document.needs_pass for document in inputs) or sum(map(len, inputs)) > MAX_PAGES:
            raise ValueError("The PDF is encrypted or exceeds the page limit.")
        result = stack.enter_context(pymupdf.open())
        if job["operation"] == "create":
            compose_pdf(result, job, pymupdf)
        elif job["operation"] == "split":
            for number in job["pages"]:
                if number > len(inputs[0]):
                    raise ValueError("The requested PDF page does not exist.")
                result.insert_pdf(inputs[0], from_page=number - 1, to_page=number - 1)
        else:
            for document in inputs:
                result.insert_pdf(document)
            if job["operation"] == "edit":
                result[job["pages"][0] - 1].add_text_annot((40, 40), job["text"])
        with TemporaryDirectory(dir="/tmp") as directory:
            staged = Path(directory) / "result.pdf"
            result.save(staged, deflate=True)
            with staged.open("rb") as generated, target.open("wb") as output:
                shutil.copyfileobj(generated, output)


def extract(source, kind, language=None):
    if kind == "pdf":
        import pymupdf

        with pymupdf.open(source, filetype="pdf") as document:
            if document.needs_pass or len(document) > MAX_PAGES:
                raise ValueError("The PDF is encrypted or exceeds the page limit.")
            pages = []
            remaining = MAX_TEXT
            for page in document:
                if remaining <= 0:
                    break
                text = page.get_text()
                if language and not text.strip():
                    text = page.get_text(textpage=page.get_textpage_ocr(language=language, dpi=150))
                pages.append(text[:remaining])
                remaining -= len(pages[-1])
            return "\n".join(pages), "pymupdf", pages
    if kind == "docx":
        from docx import Document

        document = Document(str(source))
        text = "\n".join(block.text for block in paragraphs(document))
        return text[:MAX_TEXT], "python-docx", None
    if kind == "pptx":
        from pptx import Presentation

        deck = Presentation(str(source))
        lines = []
        for slide in deck.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    lines.append(shape.text)
                if shape.has_table:
                    lines.extend("\t".join(cell.text for cell in row.cells) for row in shape.table.rows)
        return "\n".join(lines)[:MAX_TEXT], "python-pptx", None
    from openpyxl import load_workbook

    book = load_workbook(source, read_only=True, keep_links=False)
    lines = []
    length = 0
    try:
        for sheet in book.worksheets[:50]:
            lines.append(f"[{sheet.title}]")
            length += len(lines[-1])
            for row in sheet.iter_rows(max_row=min(sheet.max_row or 2000, 2000), max_col=100, values_only=True):
                lines.append("\t".join("" if cell is None else str(cell) for cell in row).rstrip("\t"))
                length += len(lines[-1]) + 1
                if length >= MAX_TEXT or len(lines) >= 5000:
                    return "\n".join(lines)[:MAX_TEXT], "openpyxl", None
        return "\n".join(lines)[:MAX_TEXT], "openpyxl", None
    finally:
        book.close()


def chart(job, target, kind):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    accent, compact = document_style(job)
    fig = Figure(figsize=(8, 4.5) if compact else (9.5, 5.5), layout="constrained", facecolor="white")
    FigureCanvasAgg(fig)
    axes = fig.subplots()
    labels, values = zip(*job["points"], strict=True)
    positions = range(len(labels))
    if job["chart"] == "bar":
        axes.bar(positions, values, color=f"#{accent}")
    else:
        axes.plot(positions, values, color=f"#{accent}", marker="o", markersize=3)
    title = "\n".join(wrap(job["text"][:160], width=40 if compact else 52))
    axes.set_title(title, loc="left", color=f"#{accent}", fontweight="bold", pad=8 if compact else 14)
    step = max(1, (len(labels) + 9) // 10)
    ticks = positions[::step]
    axes.set_xticks(ticks, [labels[index][:18] + ("…" if len(labels[index]) > 18 else "") for index in ticks])
    axes.tick_params(axis="x", labelrotation=35, labelsize=8, colors=f"#{INK}")
    axes.tick_params(axis="y", labelsize=9, colors=f"#{INK}")
    axes.spines[["top", "right"]].set_visible(False)
    axes.set_axisbelow(True)
    axes.grid(axis="y", color="#D9E0E5", linewidth=0.7)
    fig.savefig(target, format=kind, dpi=140)


def preview_png(page, max_edge):
    import pymupdf

    rect = page.rect
    zoom = min(1.5, max_edge / max(rect.width, rect.height, 1))
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes()


def render_pdf(source, target, index):
    from base64 import b64encode

    import pymupdf

    with pymupdf.open(source, filetype="pdf") as document:
        if document.needs_pass or not 1 <= len(document) <= MAX_PAGES:
            raise ValueError("The requested PDF preview page is unavailable.")
        if index is None:
            with ZipFile(target, "w") as pages:
                for page in document:
                    pages.writestr(f"{page.number}.png", preview_png(page, 1200))
            return
        if not 0 <= index < len(document):
            raise ValueError("The requested PDF preview page is unavailable.")
        image = preview_png(document[index], 1400)
        target.write_text(json.dumps({"pages": len(document), "image": b64encode(image).decode()}))


def render_office(source, target, index):
    converter = shutil.which("libreoffice") or shutil.which("soffice")
    if not converter:
        raise SystemExit(4)
    with TemporaryDirectory(dir="/tmp") as directory:
        work = Path(directory)
        subprocess.run(
            [converter, f"-env:UserInstallation={(work / 'profile').as_uri()}", "--headless", "--norestore",
             "--convert-to", "pdf", "--outdir", directory, str(source)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=True,
            env={**os.environ, "MAX_CONCURRENCY": "2"},
        )
        render_pdf(work / source.with_suffix(".pdf").name, target, index)


def run(job, sources, target):
    kind = job["format"]
    operation = job["operation"]
    for path in sources:
        if path.suffix[1:] in OFFICE_FORMATS:
            validate_archive(path)
    source = sources[0] if sources else None
    if operation == "preview":
        renderer = render_office if source.suffix[1:] in OFFICE_FORMATS else render_pdf
        renderer(source, target, job.get("page"))
    elif operation in {"index", "extract", "ocr"}:
        text, extractor, pages = extract(source, source.suffix[1:], job.get("language") if operation == "ocr" else None)
        target.write_text(json.dumps([text, extractor, pages]) if operation == "index" else text, encoding="utf-8")
    elif kind == "docx":
        word(job, source, target)
    elif kind == "pptx":
        slides(job, sources, target)
    elif kind == "xlsx":
        spreadsheet(job, source, target)
    elif kind == "pdf":
        pdf(job, sources, target)
    elif kind in {"png", "svg"}:
        chart(job, target, kind)
    elif kind == "html":
        target.write_text(html_document(job), encoding="utf-8")
    elif kind in {"csv", "tsv"}:
        with target.open("w", newline="", encoding="utf-8") as output:
            csv.writer(output, delimiter="\t" if kind == "tsv" else ",").writerows(job["rows"])
    elif kind == "json":
        target.write_text(json.dumps(json.loads(job["text"]), ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        target.write_text(job["text"], encoding="utf-8")


if __name__ == "__main__":
    limit = int(sys.argv[1])
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    try:
        job = json.load(sys.stdin)
        sources = [
            Path("/work/inputs") / f"{index:02d}" / Path(filename).name
            for index, filename in enumerate(job.get("source_filenames", []))
        ]
        if not sources:
            sources = sorted(Path("/work").glob("source-*"))
        if job["operation"] == "ocr":
            if not Path("/usr/bin/tesseract").is_file():
                sys.exit(3)
            tessdata = next(Path("/usr/share/tesseract-ocr").glob("*/tessdata"), None)
            if tessdata is None or not all(
                re.fullmatch(r"[a-zA-Z0-9_]+", code) and (tessdata / f"{code}.traineddata").is_file()
                for code in job["language"].split("+")
            ):
                sys.exit(3)
            os.environ["TESSDATA_PREFIX"] = str(tessdata)
        run(job, sources, Path("/work/result"))
    except Exception:  # noqa: BLE001 -- Parser details stay inside the isolated process.
        sys.exit(2)
