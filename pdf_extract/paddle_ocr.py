"""PaddleOCR in a process of its own: when it runs out of memory it ends with an access violation,
which would take the whole program down, and every other PDF of the run with it.

As a module it is that process: images come in on stdin and lines go out on stdout, pickled. It
ends when its stdin is closed, so also when the program that started it is gone."""
import os
import pickle
import subprocess
import sys
from pathlib import Path


class PaddleProcess:
    def __init__(self, language):
        self.language, self.process = language, None

    def read_lines(self, image):
        """What scans.ocr_lines() returns, for a file path or a numpy array."""
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen([sys.executable, "-m", "pdf_extract.paddle_ocr", self.language],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            cwd=Path(__file__).resolve().parent.parent)
        try:
            pickle.dump(image, self.process.stdin)
            self.process.stdin.flush()
            ok, answer = pickle.load(self.process.stdout)
        except (OSError, EOFError) as ex:
            raise RuntimeError(f"PaddleOCR stopped (exit code {self.process.wait()})") from ex
        if not ok:
            raise RuntimeError(f"PaddleOCR: {answer}")
        return answer


def main(language):
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                               # Paddle prints: not between the answers
    from pdf_extract.config import PADDLE_ONEDNN
    from pdf_extract.scans import ocr_lines
    ocr = None
    while True:
        try:
            image = pickle.load(sys.stdin.buffer)
        except EOFError:
            return
        try:
            if ocr is None:
                from paddleocr import PaddleOCR
                try:   # 3.x; our own clean-up straightens pages, so no unwarping. The small detection model:
                    # the default one for these scripts needs minutes and many GB a page
                    ocr = PaddleOCR(text_detection_model_name="PP-OCRv6_small_det",
                                    text_recognition_model_name=PaddleOCR._get_ocr_model_names(None, language, None)[1],
                                    use_doc_orientation_classify=False, use_doc_unwarping=False,
                                    # (turned lines would be read all the same, and hide that a page is upside down)
                                    use_textline_orientation=False, enable_mkldnn=PADDLE_ONEDNN)
                except (TypeError, AttributeError):
                    ocr = PaddleOCR(lang=language, use_angle_cls=True)   # 2.x
            answer = True, ocr_lines(ocr, image)
        except Exception as ex:
            answer = False, f"{type(ex).__name__}: {ex}"
        pickle.dump(answer, out)
        out.flush()


if __name__ == "__main__":
    main(sys.argv[1])
