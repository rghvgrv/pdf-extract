"""Prompts for the local models (<<TEXT>> / <<HINT>> / <<ROWS>> are replaced)."""


# ======================================================================
# PROMPTS  (<<TEXT>> / <<HINT>> are replaced, so JSON braces need no escaping)
# ======================================================================

VISION_PROMPT = """You are looking at one image cut out of a PDF page. <<HINT>>
Describe only what is really visible. Never guess.

Return ONLY JSON with exactly these keys:
{
  "imageType": "chart, diagram, table, photo, logo, signature, stamp, qr_code, bar_code, screenshot, map, scan, decorative or other",
  "title": "",
  "description": "",
  "visibleText": "",
  "keyFacts": [],
  "chart": null
}

- description: 2-5 sentences on what the image shows and what it means.
- visibleText: all readable text in the image, one line per line.
- keyFacts: numbers, dates, names and findings a reader would look up.
- If the image is a chart or graph, "chart" is:
  {"chartType": "bar, line, pie, scatter, area or other", "xAxis": "", "yAxis": "",
   "unit": "", "categories": [], "series": [{"name": "", "values": []}],
   "estimated": false}
  categories = the x-axis labels (or pie slices), in order. Each series has one
  value per category, in the same order, as a number, or null when it can't be
  read. Use the printed data labels when there are any; otherwise read the
  values off the axis and set "estimated": true.
- If the image carries no information (page background, texture, gradient,
  border, ornament, hologram, security pattern), set imageType to "decorative"
  and leave everything else empty.
"""

SECTION_PROMPT = """Below is one part of a longer document. Return ONLY JSON:
{"keyFacts": [{"field": "", "value": "", "page": 0}]}

keyFacts: at most 15, the most important: names of people and organisations,
IDs and reference numbers, dates, amounts and prices, addresses, contact details,
terms. One value per fact, copied exactly as written - no lists, no descriptions.
"page" is the number of the nearest [Page N] line above it.
Use only what is in the text.

Document part:

<<TEXT>>
"""

# analysis.document_type() keeps the answer to this list
DOCUMENT_TYPES = ("invoice", "receipt", "purchase order", "payslip", "bank statement", "financial statement", "tax form",
                  "contract", "form", "survey", "letter", "certificate", "policy", "manual", "report", "research paper",
                  "presentation", "resume", "price list", "other")

ANALYSIS_PROMPT = """Analyze this document. It can be any kind of document.
For a long one you get its headings and its first pages.

Return ONLY JSON with exactly these keys:
{
  "documentTitle": "", "documentType": "", "language": "", "confidence": 0,
  "issuer": "", "recipients": [], "documentDate": "", "referenceNumber": "",
  "shortSummary": "", "topics": [],
  "keyFacts": [{"field": "", "value": "", "page": 0}]
}

- documentType: exactly one of: <<TYPES>>.
- confidence: 0-100, how sure you are about documentType.
- issuer: who issued or wrote it (letterhead, logo, sender, signatory).
- documentDate / referenceNumber: copied exactly as written.
- shortSummary: one sentence on what the document is about.
- keyFacts: at most 15: names, IDs, dates, amounts, addresses, contacts. One
  value per fact, copied exactly - no lists, no descriptions - with the page
  from the nearest [Page N] line.
- Use only information in the document. Leave a field empty rather than guess.

Document:

<<TEXT>>
""".replace("<<TYPES>>", ", ".join(DOCUMENT_TYPES))


TABLE_MEANING_PROMPT = """The image shows one table from a PDF. Below are its rows as they were read
from the PDF: cells separated by " | ", an empty cell is "-".

<<ROWS>>

Answer these questions about the table. Return ONLY JSON:
{"titleRows": 0, "headerRows": 1, "layout": "grid", "continuationRows": [], "groupRows": []}

- titleRows: how many rows at the very top are a title or caption, not column names (0, 1 or 2).
- headerRows: how many rows after the title rows are column headers. 0 if there are none,
  for example a list of fields with labels on the left and their values on the right.
- layout: "key-value" if every row is a label with its value beside it (labels down the
  left such as "Name", "Date", "Address"; possibly two label/value pairs per row),
  otherwise "grid". A list of records with the same columns in every row (invoice or
  order lines: description, quantity, price, amount; transactions; items) is always
  "grid", even with 2 or 4 columns.
- continuationRows: the numbers of rows (e.g. 7 for R7) that are not a new record but the
  wrapped next line of the row above. [] if there are none.
- groupRows: the numbers of rows below the header that are a heading for the rows under
  them (e.g. a site, account or category name), not data. [] if there are none.
"""


ANSWER_PROMPT = """Question: <<QUESTION>>

Answer it using ONLY the numbered excerpts from PDF documents below. Tables are in Markdown: find the row and the column the question asks about and read the cell where they meet.

<<EXCERPTS>>

Write the answer as one or two full sentences. Copy numbers, amounts, dates and names exactly as written in the excerpts. After each sentence put the number of the excerpt it comes from in brackets, like: The rate is $10.00 [2]. If the excerpts hold nothing about the question, say so.

Question: <<QUESTION>>
Answer:"""
