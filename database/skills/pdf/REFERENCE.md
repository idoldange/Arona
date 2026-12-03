# PDF Processing — Sandbox Reference

Installed in the sandbox: `pypdf`, `reportlab`, `pymupdf` (import as `fitz`), `pdfplumber`.

NOT installed — do not call these: poppler-utils (`pdftoppm`, `pdftotext`, `pdfimages`), `qpdf`, `pypdfium2`, `pdf2image`, `pytesseract`, LibreOffice. Use the PyMuPDF recipes below instead.

## Render pages to images

```python
import fitz  # PyMuPDF
doc = fitz.open("input.pdf")
for i, page in enumerate(doc):
    page.get_pixmap(dpi=150).save(f"page_{i+1}.png")
```

## Extract text

```python
import fitz
doc = fitz.open("input.pdf")
text = "\n".join(page.get_text() for page in doc)
print(text[:4000])
```

`pdfplumber` is better for tables:

```python
import pdfplumber
with pdfplumber.open("input.pdf") as pdf:
    for page in pdf.pages:
        for table in page.extract_tables():
            print(table)
```

## Text with coordinates

```python
import fitz
page = fitz.open("input.pdf")[0]
for block in page.get_text("dict")["blocks"]:
    if block.get("type") == 0:
        for line in block["lines"]:
            for span in line["spans"]:
                print(span["bbox"], span["text"])
```

## Extract embedded images

```python
import fitz
doc = fitz.open("input.pdf")
for pno in range(len(doc)):
    for img in doc[pno].get_images(full=True):
        data = doc.extract_image(img[0])
        with open(f"img_{pno}_{img[0]}.{data['ext']}", "wb") as f:
            f.write(data["image"])
```

## Merge / split / rotate / encrypt

Use `pypdf` (see SKILL.md for merge and split):

```python
from pypdf import PdfReader, PdfWriter

writer = PdfWriter()
for page in PdfReader("input.pdf").pages:
    writer.add_page(page)
writer.encrypt("password")
with open("protected.pdf", "wb") as f:
    writer.write(f)
```

## Create PDFs

Use `reportlab` (see SKILL.md) or PyMuPDF:

```python
import fitz
doc = fitz.open()
page = doc.new_page()
page.insert_text((72, 72), "Hello from Arona")
doc.save("created.pdf")
```

## OCR

No OCR engine is installed. If a PDF is a scan with no text layer, say so and offer to render the pages to PNG instead of guessing the content.
