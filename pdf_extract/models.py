"""Docling and PaddleOCR, loaded once on first use and shared by every PDF."""
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
from docling.document_converter import DocumentConverter, PdfFormatOption

from pdf_extract.config import IMAGE_SCALE, OTHER_SCRIPTS, PADDLE_ONEDNN, PICTURE_CLASSIFICATION
from pdf_extract.runlog import log


# ======================================================================
# MODELS - loaded once, on first use, shared by every PDF of a run
# ======================================================================

class Models:
    def __init__(self, settings):
        self.settings = settings
        self._converters = {}
        self._ocr = None
        self.ocr_unavailable = None
        self.classifier_ok = PICTURE_CLASSIFICATION

    def _converter(self, do_ocr, classify):
        key = (do_ocr, classify)
        if key not in self._converters:
            log(f"   loading Docling models (OCR {'on' if do_ocr else 'off'}"
                f"{', picture classifier' if classify else ''}) ...")
            o = PdfPipelineOptions()
            o.do_ocr = do_ocr
            o.do_table_structure = True
            o.generate_picture_images = True
            o.images_scale = IMAGE_SCALE
            if classify and hasattr(o, "do_picture_classification"):
                o.do_picture_classification = True
            t = o.table_structure_options
            if hasattr(t, "mode"):
                t.mode = TableFormerMode.ACCURATE
            if hasattr(t, "do_cell_matching"):
                t.do_cell_matching = True
            self._converters[key] = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)})
        return self._converters[key]

    def convert(self, pdf_path, do_ocr, run):
        """Docling conversion; without the picture classifier if (only) that fails."""
        if not self.classifier_ok:
            return self._converter(do_ocr, False).convert(str(pdf_path))
        try:
            return self._converter(do_ocr, True).convert(str(pdf_path))
        except Exception as ex:
            first_error = ex
        result = self._converter(do_ocr, False).convert(
            str(pdf_path))   # raises if not
        self.classifier_ok = False
        run.warn(f"Docling picture classifier unavailable ({first_error}) - image kinds "
                 "come from the vision model only")
        return result

    def ocr(self, run):
        """The OCR engine for the language: RapidOCR, else PaddleOCR (3.x, or 2.x as a
        fallback), or None if neither is installed."""
        if self._ocr is None and self.ocr_unavailable is None and self.settings.language not in OTHER_SCRIPTS:
            try:
                from rapidocr import EngineType, RapidOCR
                torch = EngineType.TORCH
                # every line is returned with its score: scans.py leaves out the weak ones and counts them
                self._ocr = RapidOCR(params={"Global.log_level": "error", "Global.text_score": 0.0,
                                             "Det.engine_type": torch, "Cls.engine_type": torch, "Rec.engine_type": torch})
            except Exception as ex:
                run.warn(f"RapidOCR not available ({ex}) - PaddleOCR is used, which is much slower")
        if self._ocr is None and self.ocr_unavailable is None:
            try:
                from paddleocr import PaddleOCR
            except ImportError as ex:
                self.ocr_unavailable = str(ex)
            else:
                lang = self.settings.language
                try:   # 3.x; our own clean-up straightens pages, so no unwarping
                    self._ocr = PaddleOCR(lang=lang, use_doc_orientation_classify=False,
                                          use_doc_unwarping=False, use_textline_orientation=True,
                                          enable_mkldnn=PADDLE_ONEDNN)
                except Exception:
                    try:
                        self._ocr = PaddleOCR(
                            lang=lang, use_angle_cls=True)   # 2.x
                    except Exception as ex:
                        self.ocr_unavailable = str(ex)
            if self.ocr_unavailable:
                run.warn(f"PaddleOCR not available ({self.ocr_unavailable}) - "
                         "pip install paddleocr paddlepaddle")
        return self._ocr
