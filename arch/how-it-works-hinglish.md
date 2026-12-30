# How it works, in simple words

Yeh file aasaan Hinglish mein samjhati hai ki PDF Extract kya karta hai aur kaise. Technical details ke liye [README.md](README.md), [flowchart.md](flowchart.md) aur [llm-usage.md](llm-usage.md) dekhein.

**Ek line mein:** PDF andar jaata hai; text, tables, images aur charts bahar aate hain; aur aakhir mein program khud check karta hai ki kuch chhoota toh nahi.

Socho ek student kitaab dekh kar notes bana raha hai. Kitaab = PDF, notes = hamara output. Phir koi notes ko kitaab se milata hai.

## Pehle badi tasveer

PDF 7 steps se guzarti hai:

| Step | Kya hota hai |
|---|---|
| 1. Parse | PDF khulti hai, scanned pages saaf hokar OCR hote hain, page ka layout samjha jaata hai |
| 2. Clean text | Watermark, header aur footer alag, toote paragraph jodna |
| 3. Tables | Tables nikaalna |
| 4. Images aur charts | Pictures save karna, charts ka data nikaalna |
| 5. Markdown | `document.md` aur chunks banana |
| 6. Analysis | AI se document ka type, title, ek line ki summary aur key facts (optional) |
| 7. Accuracy | Khud ka check, aur PDF dobara bana kar milana |

## Sawaal

1. [Output mein kya milta hai?](#1-output-mein-kya-milta-hai)
2. [Accuracy kaise check hoti hai?](#2-accuracy-kaise-check-hoti-hai)
3. [Accuracy ka calculation kya hai, aur words kaun ginta hai?](#3-accuracy-ka-calculation-kya-hai-aur-words-kaun-ginta-hai)
4. [Score kam aaye toh kya karein?](#4-score-kam-aaye-toh-kya-karein)
5. [Table kaise banti hai?](#5-table-kaise-banti-hai)
6. [Table ka high, medium, low kya hai?](#6-table-ka-high-medium-low-kya-hai)
7. [Kai pages par chalne wali table?](#7-kai-pages-par-chalne-wali-table)
8. [Scanned page ya photo mein table?](#8-scanned-page-ya-photo-mein-table)
9. [Do-column wala form?](#9-do-column-wala-form)
10. [Summary kaise banti hai?](#10-summary-kaise-banti-hai)
11. [Kya summary zaroori hai?](#11-kya-summary-zaroori-hai)
12. [Document ka type kaise pata chalta hai?](#12-document-ka-type-kaise-pata-chalta-hai)
13. [AI ko context kaise milta hai?](#13-ai-ko-context-kaise-milta-hai)
14. [600 pages ka PDF ho toh?](#14-600-pages-ka-pdf-ho-toh)
15. [Score kam ho toh chunks ka kya hota hai?](#15-score-kam-ho-toh-chunks-ka-kya-hota-hai)
16. [Second opinion check kya hai? (abhi sirf idea)](#16-second-opinion-check-kya-hai-abhi-sirf-idea)
17. [AI kahan use hota hai, aur kahan nahi?](#17-ai-kahan-use-hota-hai-aur-kahan-nahi)
18. [Images aur charts ka kya hota hai?](#18-images-aur-charts-ka-kya-hota-hai)
19. [Text ki safai mein kya hota hai?](#19-text-ki-safai-mein-kya-hota-hai)
20. [PDF se sawaal-jawab (RAG) kaise hota hai?](#20-pdf-se-sawaal-jawab-rag-kaise-hota-hai)
21. [Kaise chalayein?](#21-kaise-chalayein)
22. [Time, RAM aur privacy](#22-time-ram-aur-privacy)
23. [Kis par kitna bharosa karein?](#23-kis-par-kitna-bharosa-karein)
24. [Kya nahi hota?](#24-kya-nahi-hota)
25. [Aage kya karna hai?](#25-aage-kya-karna-hai)
26. [PDF mein dikkat ho toh?](#26-pdf-mein-dikkat-ho-toh)
27. [Mushkil shabd, aasaan matlab](#27-mushkil-shabd-aasaan-matlab)

---

## 1. Output mein kya milta hai?

Har PDF ka ek folder banta hai, `output/<date-time>/<PDF ka naam>/`:

| File | Kya hai |
|---|---|
| `document.md` | Poora text, padhne layak. Yahi main output hai |
| `document.json` | Sab details: quality report, emails, links, form fields, signatures, comments |
| `tables/` | Har table, CSV (Excel mein khulta hai) aur JSON mein |
| `images/`, `charts/` | Pictures, aur charts ka data |
| `analysis.json` | AI se: document ka type, title, ek line ki summary aur key facts |
| `text_chunks.jsonl`, `table_chunks.jsonl` | Chhote tukde, taaki PDF se sawaal-jawab (RAG) ho sake |
| `rebuilt.pdf`, `rebuild.json` | Nikale hue data se dobara bani PDF, aur asli se uska milaan |
| `scans_cleaned.pdf` | Sirf scan ke liye: saaf kiye hue pages, jinme text search ho sakta hai |
| `attachments/` | PDF ke andar lagi files |

## 2. Accuracy kaise check hoti hai?

Har run ke aakhir mein (step 7) program khud check karta hai:

| Cheez | Check | Warning kab |
|---|---|---|
| **Text** | PDF ke words output mein mile ya nahi | page par 90 % se kam |
| **Scanned page** | OCR (photo se text padhne wala tool) kitna sure tha | average 0.85 se kam. Scanned page waise bhi hamesha check list mein aata hai |
| **Table** | Structure samajhne mein doubt tha ya nahi | confidence `low` |
| **Chart** | Number PDF ki drawing se aaye ya andaze se | andaza ho, ya AI ne picture se padha ho |
| **Key facts** | AI ki likhi value text mein hai ya nahi, aur uska label uske paas hai ya nahi | koi ek na mile |
| **AI ki summary aur description** | Unke numbers aur naam PDF mein hain ya nahi | nahi mile |
| **Aur bhi** | Formula, watermark jaisa text, table ki photo, kharab file | mile toh hamesha |

AI wali cheezon ka ek **AI score** banta hai: check ki hui cheezon mein se kitni PDF ne confirm ki. 16 mein se 14 = 87.5 %. Yeh score kisi AI se nahi poochha jaata. Numbers, naam aur labels hi dekhe jaate hain, vaakya ka matlab nahi.

Alag se ek **exam** bhi hai: ek test PDF ki 23 tables ke sahi jawab pehle se likhe hain. Code badalne ke baad output unse milaya jaata hai (`evaluate_extraction.py`).

**Kya nahi pakda jaata:**

- Words sab aa gaye par order ulta-pulta hai.
- Sahi number galat column mein chala gaya.
- OCR ne galat padha, par use poora yakeen tha.

Rebuild score words ki jagah milata hai, isliye pehli do galtiyan kabhi-kabhi dikha deta hai. Par sahi pages ko bhi kam score mil sakta hai, aur woh check list mein nahi jaata.

## 3. Accuracy ka calculation kya hai, aur words kaun ginta hai?

Words hamara Python code ginta hai, AI nahi. PyMuPDF library PDF ke andar ka text nikaalti hai, phir `accuracy.py` dono taraf ke words milata hai.

```
text score = output mein mile words / PDF ke words x 100
```

**Example:** page par 200 words hain, output mein 198 mile. Score = 99 %.

- Ek word PDF mein 3 baar hai aur output mein 2 baar, toh 2 hi gine jaate hain.
- Watermark, header aur footer nahi gine jaate.
- Poore document ka score = saare pages ke mile words / saare words.
- Scanned page ka score nahi banta. Uska text khud OCR se aaya hai, toh milane ke liye asli text hai hi nahi.

## 4. Score kam aaye toh kya karein?

Program khud kuch theek nahi karta, sirf batata hai. Doubtful cheezein wajah ke saath **"To check"** list mein aati hain: web UI ke Quality page par, aur `document.json` mein `quality.toCheck` ke andar.

1. List mein likha page ya table kholo.
2. Asli PDF se milao.
3. Galti code ki ho, toh code theek karke PDF dobara chalao.

## 5. Table kaise banti hai?

1. **Dhoondho:** Docling batata hai ki page par table kahan hai. Jo chhoot jaaye, use hamara code dhoondhta hai.
2. **Words uthao:** PDF ke apne words aur unki position.
3. **Grid banao:** lines hain toh lines se rows aur columns. Lines nahi hain toh khaali jagah dekh kar.
4. **Matlab samjho:** title kaunsa hai, header kaunsa, kaunsi row upar wali ka hi hissa hai.
5. **Jodo:** table agle page par chal rahi ho toh dono hisse ek karo.
6. **Save karo:** CSV, JSON aur chunks.

Rules ko doubt ho toh AI se poocha ja sakta hai, jaise "header kitni rows ka hai?". AI sirf structure batata hai, **table ke numbers kabhi nahi likhta**.

Digital PDF mein number seedha PDF se aata hai. Isliye galti aam taur par number ki nahi, **jagah** ki hoti hai: galat column, do rows ka judna, ya galat header.

## 6. Table ka high, medium, low kya hai?

| Confidence | Matlab |
|---|---|
| `high` | Program ko doubt nahi tha, ya doubt tha aur AI ne bhi wahi kaha |
| `medium` | Doubt tha, aur AI ke jawab se structure badla |
| `low` | Doubt baaki hai, jaise header andaze se chuna, ya ek cell mein kai numbers mil gaye |

- `high` ka matlab "doubt nahi tha" hai, "100 % sahi" nahi.
- `low` table output se hat-ti nahi. Warning ke saath rehti hai, use PDF se mila kar dekho.
- `--no-vision` se tables ki AI madad band ho jaati hai (`--table-llm auto` se wapas on hoti hai). `--no-llm` se nahi. Web UI mein yeh madad sirf **Full** mode mein on hoti hai.

## 7. Kai pages par chalne wali table?

Page 1 ki aakhri table aur page 2 ki pehli table tab judti hain jab:

- beech mein koi asli text na ho (footer ya "carried forward" jaisi line chalti hai),
- page 2 wali ka apna naya caption na ho,
- columns match karein, ya Docling / "Continued" bataye ki table chal rahi hai.

Judne par yeh sab saath chalta hai:

- **Header:** page 2 par dobara chhapa header hat jaata hai, page 1 wala poori table par lagta hai.
- **Group:** page 1 ka "Region: North" page 2 ki rows par bhi lagta hai, naya group aane tak.
- **Tooti row:** aadhi row page 1 par aur aadhi page 2 par ho, toh jud sakti hai.
- **Confidence:** sabse kamzor hisse wala lagta hai.

3 ya zyada pages par bhi yahi hota hai.

## 8. Scanned page ya photo mein table?

**Program ko kaise pata chalta hai ki page scan hai?** Page par 50 se kam characters ka text ho, aur padhne layak photo ya drawing ho. Khaali page scan nahi maana jaata.

**Poora page scan ho:**

1. Photo saaf hoti hai: seedhi, roshni barabar, dhabbe kam.
2. RapidOCR har word aur uski position padhta hai.
3. Table ki lines photo mein dhoondhi jaati hain.
4. Phir wahi grid wala tareeka chalta hai. Grid na bane toh Docling ki apni reading li jaati hai, `low` ke saath.

Yahan numbers ki guarantee nahi hai. OCR galat padh sakta hai, jaise 10² ko 102. Zaroori numbers PDF se mila lo.

**Digital page ke andar table ki photo ho:** rows aur columns nahi bante. Sirf photo ka text milta hai aur warning aati hai.

**Seedhi `.jpg` ya `.png` file:** nahi chalti. Pehle uski PDF banao.

## 9. Do-column wala form?

Report ke lambe paragraphs mein pehle poora left column padha jaata hai, phir right. Form mein aisa nahi hota: wahan label aur value ki position se jodi banti hai. Har column ki apni Field / Value table banti hai.

4 tarah ke chhote forms banakar test kiya (31 December 2026), charon sahi:

| Form ka style | Nateeja |
|---|---|
| `Name: Asha`, bina line | Field / Value table |
| Fillable PDF (computer par bharne wala) | Field / Value table |
| Value line ke upar likhi ho | Field / Value table |
| Label upar, value neeche box mein | Field / Value table, khaali box khaali value rehta hai |

**Dhyan rahe:** box wala form tabhi pehchana jaata hai jab kam se kam 3 box paas-paas hon aur beech mein koi aur text na chhapa ho. Warna labels aur values alag-alag lines rehti hain, aur koi warning nahi aati.

## 10. Summary kaise banti hai?

Lambi summary nahi banti. AI **ek line** likhta hai ki document kis baare mein hai, aur saath mein type, title, issuer, date aur key facts deta hai.

AI ek baar mein lagbhag 6,000 tokens (text ke chhote tukde) hi padh sakta hai.

- **Chhota PDF:** poora ek hi baar mein jaata hai.
- **Bada PDF:** pages ke group bante hain. Har group se key facts nikalte hain. Phir ek aakhri call mein headings aur document ka shuruaati text jaata hai, aur usse type, title aur ek line banti hai.
- **`--fast`:** ek hi call, sirf headings aur shuru ka text. Baad ke pages ke key facts chhoot sakte hain.
- **`--no-llm`:** inme se kuch nahi banta.

## 11. Kya summary zaroori hai?

**Extraction ke liye nahi.** Text, tables, images, charts aur chunks summary ke bina bhi bante hain. Sawaal-jawab (RAG) bhi summary use nahi karta. Isliye lambi summary hata di gayi, sirf ek line rakhi hai.

| Kaam | AI analysis chahiye? |
|---|---|
| Sirf text ya tables nikaalna | Nahi, `--no-llm` lagao |
| RAG / sawaal-jawab | Nahi |
| Jaldi pata karna ho ki document kya hai | Haan: type, title, ek line |
| Invoice ya contract se naam, date, amount | Haan: key facts |

## 12. Document ka type kaise pata chalta hai?

AI apne jawab mein ek alag field deta hai: `documentType`. Yeh ek fixed list mein se hi hota hai: invoice, receipt, payslip, bank statement, contract, form, report, resume waigra. List mein na ho toh `other`.

- **Type** batata hai ki document kya hai.
- **Key facts** andar ki details dete hain: naam, date, amount.
- **Ek line ki summary** tab kaam aati hai jab type "report" jaisa general ho.

AI "Tax Invoice" ya "Pay Slip" likhe, tab bhi code use list ke shabd (`invoice`, `payslip`) mein badal deta hai.

## 13. AI ko context kaise milta hai?

AI ko pichhla call yaad nahi rehta. Har call nayi hoti hai, isliye context hamara code saath bhejta hai:

- **Har page group mein** page numbers jaate hain.
- **Aakhri call mein** headings, PDF ka title, bookmarks aur shuruaati text jaata hai.
- **Har chunk mein** file ka naam aur page number hota hai, saath mein section ki heading ya table ka caption. Lambi table toote toh header har tukde mein repeat hota hai.

## 14. 600 pages ka PDF ho toh?

Text, tables aur chunks wahi tareeke se bante hain, bas time zyada lagta hai.

- **Type, title aur ek line:** headings aur shuru ke pages se, ek hi call mein.
- **Key facts:** AI ko saare pages padhne padte hain. 600 pages par lagbhag 50 se 160 calls, page kitna bhara hai us par. `--fast` mein sirf 1 call.

Yeh hisaab chhote test PDFs ke pages se lagaya hai. 600 pages ka PDF abhi tak chala kar nahi dekha gaya.

Kisi khaas sawaal ka jawab chahiye toh RAG use karo (section 20).

## 15. Score kam ho toh chunks ka kya hota hai?

Chunk hataya nahi jaata, kyunki doubtful table sahi bhi ho sakti hai. Uspar **wajah likh di jaati hai** (`toCheck`), aur jab jawab us chunk se aaye toh saath mein warning aati hai:

```
CHECK THE PDF: excerpt [2], page 12: scanned page: ...
```

Nishaan in par lagta hai: jis page ka text kam mila, scanned page, `low` table, andaze wala chart, formula wala page, table ya chart jo sirf picture reh gaya, watermark jaisa text, aur kharab file ke saare pages.

**Dhyan rahe:**

- Warning sirf wahan aati hai jahan program ko khud doubt tha. Galat table `high` ban gayi, toh warning nahi aayegi.
- Purane output mein yeh nishaan nahi hain. PDF dobara chalao, phir `rag.embed` bhi.
- AI ki summary aur key facts chunks mein nahi jaate.

## 16. Second opinion check kya hai? (abhi sirf idea)

Jaise do log wahi table alag-alag copy karein, phir dono copies milayein. Ek hamara grid, doosra Docling ki apni reading.

Maano PDF mein Tax khaali hai aur Total 500 hai:

| Reading | Item | Tax | Total |
|---|---|---|---|
| Pehli | Bin | 500 | |
| Doosri | Bin | | 500 |

500 dono mein hai, isliye words ki ginti farq nahi pakdegi. Dono readings ko milane se farq dikh jaayega aur warning di ja sakti hai.

Yeh sirf samjhane ka example hai. Chhoti test tables mein khaali Tax column sahi padha gaya. Yeh check abhi bana nahi hai: [issue #30](https://github.com/rghvgrv/pdf-extract/issues/30).

**Limits:** dono readings same galti karein toh pakad nahi aayegi, aur scan mein OCR ka galat number dono mein galat hi rahega.

## 17. AI kahan use hota hai, aur kahan nahi?

Local AI models (Ollama se) sirf in jagahon par chalte hain, aur sab band kiye ja sakte hain:

| Kaam | Model | Band kaise karein |
|---|---|---|
| Type, title, ek line, key facts | `qwen2.5:7b` | `--no-llm` |
| Picture ka description, photo wale chart ka data | `qwen2.5vl:7b` | `--no-vision` |
| Table ke structure mein doubt | `qwen2.5vl:7b` | `--table-llm off` ya `--no-vision` |
| Sawaal-jawab (alag script) | `nomic-embed-text`, `qwen2.5:3b` | script mat chalao |

**Sabse bada rule:** table ki values aur drawing se bane charts ke numbers PDF se aate hain, AI se nahi. AI band ho ya fail ho jaaye, tab bhi text, tables aur aise charts bante hain.

Docling bhi andar se ek model hai, par woh sirf batata hai ki cheez **kahan** hai.

## 18. Images aur charts ka kya hota hai?

- **Chhoti, background, repeat hone wali aur sajawat ki pictures** chhod di jaati hain.
- **Drawing se bana chart** (vector): bars, lines aur pie ki drawing naap kar numbers nikalte hain. AI nahi chahiye.
- **Photo wala chart:** AI dekh kar batata hai. Yeh andaza hai, isliye check list mein aata hai.
- **Picture ka text:** OCR se. QR aur barcode bhi padhe jaate hain.
- **Description:** AI likhta hai. Uske numbers aur naam picture ke text aur page se milaye jaate hain (AI score). Bina text wali picture check nahi ho sakti.

Donut, 3D aur gradient wale charts drawing se nahi padhe jaate.

## 19. Text ki safai mein kya hota hai?

- Watermark hatta hai. Doubt ho (jaise akela grey "PAID") toh rakha jaata hai aur check list mein aata hai.
- Header, footer aur page number main text se alag hote hain.
- Column ya page par toota paragraph jodta hai.
- Checkbox ☑ / ☐ bante hain, khaali line `____` banti hai.
- Formulas seedhe text ban jaate hain: power aur fraction ka nishaan nahi rehta.

## 20. PDF se sawaal-jawab (RAG) kaise hota hai?

1. **Tukde:** text aur tables ke chunks bante hain, har ek lagbhag 2,000 characters tak.
2. **Embed:** har chunk ka matlab numbers mein badalta hai (`rag.embed`).
3. **Dhoondho:** sawaal se sabse milte-julte 5 chunks chune jaate hain.
4. **Jawab:** AI sirf un 5 chunks se jawab deta hai aur batata hai kis chunk se liya.
5. **Check:** jawab ka har number un chunks mein dhoondha jaata hai jinka AI ne naam liya. Na mile toh batata hai. Chunk doubtful page ya table se ho, toh `CHECK THE PDF` bhi likha aata hai.

Sabse achha chunk bhi 0.60 se kam mile, toh AI se poocha hi nahi jaata: "The documents do not say."

**Dhyan rahe:** yeh check banaye hue number pakadta hai. Sahi number ka galat matlab nikaala ho, toh nahi pakadta. Ek test PDF par 20 sawaalon mein se 15 sahi the, aur 5 galat jawabon mein se kisi par warning nahi aayi (`CHECK THE PDF` ke saath bhi: un tables ko program ne sahi padha tha, galti chhote AI model ki thi). Isliye zaroori jawab PDF mein dekh lo; page number saath mein aata hai.

## 21. Kaise chalayein?

```
# Tez, bina AI ke
.venv\Scripts\python.exe extract_pdfs.py report.pdf --no-llm --no-vision

# Sab kuch, AI ke saath
.venv\Scripts\python.exe extract_pdfs.py report.pdf

# Web UI, phir browser mein http://127.0.0.1:8765
.venv\Scripts\python.exe -m ui

# Sawaal-jawab
.venv\Scripts\python.exe -m rag.embed output\<run>
.venv\Scripts\python.exe -m rag.ask output\<run> "aapka sawaal"
```

| Zaroorat | Kaise chalayein |
|---|---|
| Sirf text aur tables | `--no-llm --no-vision` |
| Type aur key facts bhi | `--no-vision` |
| Bada PDF, sirf mota andaza chahiye | `--fast --no-vision` |
| Pictures ka description bhi | Bina kisi option ke |

Web UI mein 3 mode hain:

| Mode | Kya milta hai |
|---|---|
| **Quick (no AI)** | Text, tables aur drawing wale charts. AI nahi |
| **With summary** | Upar wala + type, title, ek line ki summary aur key facts |
| **Full (AI + pictures)** | Upar wala + pictures ka description, photo wale charts, table mein doubt par AI |

RAM kam ho toh UI khud halka mode chun sakta hai, aur bata deta hai.

## 22. Time, RAM aur privacy

- **Privacy:** sab kuch laptop par hota hai. PDF kahin bheji nahi jaati, aur per page koi paisa nahi lagta.
- **RAM:** 7B wale AI models ko 6 se 10 GB khaali RAM chahiye. Kam ho toh AI wala hissa fail hota hai, extraction nahi.
- **Time:** scanned page ka OCR lagbhag 14 se 18 second. AI analysis 16 GB laptop par 3 se 31 minute per document (naapa hua).
- **Dobara chalana:** AI ke purane jawab save rehte hain, toh wahi PDF wahi settings par dobara chalao toh AI se phir nahi poochha jaata.

## 23. Kis par kitna bharosa karein?

| Cheez | Bharosa | Kya karein |
|---|---|---|
| Digital PDF ka text | Zyada | Page score dekh lo |
| Digital PDF ki table, `high` | Zyada, par 100 % nahi | Paise wale numbers ek baar mila lo |
| Drawing se bana chart | Zyada | Check list dekh lo |
| Table, `low` | Kam | PDF se milao |
| Label upar, value box mein wala form | Theek | Ek nazar PDF par daal lo |
| Scanned page | Kam | Zaroori numbers PDF se milao |
| Photo wale chart ka data | Kam | Andaza samjho |
| AI ki ek line ki summary aur description | Kam | Padhne ke liye theek, faisle ke liye nahi |

**Test ke numbers:** test PDF par 23 mein se 23 tables ka structure sahi, aur 99.98 % text mila. Rules 3 test PDFs par bane hain, isliye naye tarah ke PDF par nateeja alag ho sakta hai.

## 24. Kya nahi hota?

- `.jpg`, `.png`, Word ya Excel file seedhe nahi chalti, sirf PDF.
- Scan mein sirf English par bharosa karein. Cyrillic, Arabic, Korean jaise scans nahi padhe jaate, aur Hindi par test nahi hua.
- Digital page ke andar table ki photo se rows aur columns nahi bante.
- Folder de sakte ho, par PDFs ek ke baad ek chalti hain, saath mein nahi. Yeh kai logon ke liye banaya server nahi hai.
- PyMuPDF ka licence AGPL hai: closed-source product mein daalne se pehle commercial licence chahiye.

## 25. Aage kya karna hai?

Yeh kaam abhi baaki hain:

| Kaam | Kyun |
|---|---|
| Second opinion check ([#30](https://github.com/rghvgrv/pdf-extract/issues/30)) | Galat table bhi `high` ho sakti hai |
| Text ke order ka check | Abhi sirf words gine jaate hain |
| Rebuild score ko bharose layak banana | Sahi pages ko bhi kam score mil jaata hai, isliye warning mein nahi jaata |
| Digital page mein table ki photo padhna | Sirf text milta hai |
| `.jpg` / `.png` file lena | Abhi pehle PDF banani padti hai |

## 26. PDF mein dikkat ho toh?

| Dikkat | Kya hota hai |
|---|---|
| Password laga hai | PDF nahi chalti, message aata hai. Password hata kar dobara chalao |
| File kharab ya adhoori hai | Jitna padha ja sake padha jaata hai, aur check list mein likha aata hai |
| Page ghooma hua hai | Khud seedha kiya jaata hai |
| Wahi PDF folder mein do baar hai | Doosri chhod di jaati hai |
| Folder ki ek PDF fail ho gayi | Baaki chalti rehti hain. Kaunsi fail hui, `batch_summary.json` mein likha hota hai |
| Ollama band hai ya RAM kam hai | AI wala hissa chhoot jaata hai, text aur tables phir bhi bante hain |

## 27. Mushkil shabd, aasaan matlab

| Shabd | Matlab |
|---|---|
| **Digital PDF** | Jisme text select ho sakta hai |
| **Scanned PDF** | Page ki photo, text select nahi hota |
| **Text layer** | PDF ke andar chhupa asli text |
| **OCR** | Photo dekh kar text padhna |
| **Docling** | Batata hai page par text, table aur picture kahan hai |
| **PyMuPDF** | PDF se asli words, lines aur unki position nikaalta hai |
| **RapidOCR** | Hamara OCR tool |
| **Ollama** | Laptop par AI model chalane wala program |
| **LLM** | Text samajhne aur likhne wala AI |
| **Vision model** | Picture dekhne wala AI |
| **Token** | Text ka chhota tukda. AI ki padhne ki limit isi mein naapi jaati hai |
| **Chunk** | Document ka chhota tukda, sawaal-jawab ke liye |
| **Embedding** | Text ke matlab ko numbers mein badalna, taaki milta-julta text mil sake |
| **RAG** | Pehle sahi tukde dhoondho, phir unhi se jawab do |
| **Confidence** | Program ko kitna yakeen tha. Sahi hone ki guarantee nahi |
| **Text retention** | PDF ke kitne words output tak pahunche |
| **toCheck** | Woh list jo insaan ko dekhni chahiye |
| **Vector chart** | Drawing se bana chart, photo nahi |
