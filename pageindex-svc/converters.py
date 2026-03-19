"""
Convert non-native formats (DOCX, TXT, HTML) to Markdown so PageIndex can process them.
"""

import os
import re


def txt_to_md(src: str, dst: str) -> None:
    """Treat plain-text as Markdown (PageIndex handles MD well enough)."""
    with open(src, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    with open(dst, "w", encoding="utf-8") as f:
        f.write(content)


def docx_to_md(src: str, dst: str) -> None:
    """Extract text from a DOCX, preserving heading hierarchy as Markdown."""
    from docx import Document  # type: ignore

    doc = Document(src)
    lines = []
    for para in doc.paragraphs:
        style = para.style.name if para.style else ""
        text  = para.text.strip()
        if not text:
            lines.append("")
            continue
        if style.startswith("Heading 1"):
            lines.append(f"# {text}")
        elif style.startswith("Heading 2"):
            lines.append(f"## {text}")
        elif style.startswith("Heading 3"):
            lines.append(f"### {text}")
        elif style.startswith("Heading"):
            lines.append(f"#### {text}")
        else:
            lines.append(text)

    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def html_to_md(src: str, dst: str) -> None:
    """Strip HTML tags, convert h1–h6 to Markdown headings."""
    from bs4 import BeautifulSoup  # type: ignore

    with open(src, "r", encoding="utf-8", errors="replace") as f:
        soup = BeautifulSoup(f, "lxml")

    # Remove scripts/styles
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    lines = []
    for el in soup.find_all(True):
        tag  = el.name
        text = el.get_text(" ", strip=True)
        if not text:
            continue
        if tag == "h1":
            lines.append(f"# {text}")
        elif tag == "h2":
            lines.append(f"## {text}")
        elif tag == "h3":
            lines.append(f"### {text}")
        elif tag in ("h4", "h5", "h6"):
            lines.append(f"#### {text}")
        elif tag in ("p", "li"):
            lines.append(text)

    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n\n".join(lines))


def prepare_for_pageindex(file_path: str, file_type: str, work_dir: str) -> tuple[str, str]:
    """
    Returns (path_for_pageindex, page_index_arg) where arg is --pdf_path or --md_path.
    Converts non-native formats to a temporary MD file in work_dir.
    """
    base = os.path.splitext(os.path.basename(file_path))[0]

    if file_type == "pdf":
        return file_path, "--pdf_path"

    if file_type == "md":
        return file_path, "--md_path"

    # Convert to MD
    dst = os.path.join(work_dir, f"{base}_converted.md")

    if file_type == "txt":
        txt_to_md(file_path, dst)
    elif file_type == "docx":
        docx_to_md(file_path, dst)
    elif file_type in ("html", "htm"):
        html_to_md(file_path, dst)
    else:
        # Unknown: copy as-is and hope PageIndex handles it
        import shutil
        shutil.copy(file_path, dst)

    return dst, "--md_path"
