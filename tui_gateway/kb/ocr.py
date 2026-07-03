"""图片型 PDF 内容 OCR（#25）。

PDF 里加粗标题、扫描页常以图片嵌入，文本层（get_text）抓不到 → 信息丢失。
本模块对这类内容做 OCR，仅用于**补回文本层缺的部分**（调用方做句子级去重合并），
不替换文本层（数字/表格精度仍靠文本层 + find_tables）。

平台分流：macOS → 系统 Vision OCR（ocrmac，几乎零额外体积、中文质量高）；
其他 → RapidOCR（onnxruntime，跨平台）。引擎 **lazy-install**（首次用时装），
不进基础分发包；装不上则降级（OCR 跳过、不崩，文本层照常）。
"""
import logging
import platform

logger = logging.getLogger(__name__)

_engine = None
_unavailable = False


def _lazy_install(feature: str) -> bool:
    try:
        from tools.lazy_deps import ensure

        ensure(feature, prompt=False)
        return True
    except Exception as exc:  # 网络/权限/不在 allowlist 等
        logger.warning("OCR 引擎 lazy-install 失败 (%s): %s", feature, exc)
        return False


def _build_engine():
    """按平台返回 ocr(img_path)->List[str]；依赖缺失 raise ImportError。"""
    if platform.system() == "Darwin":
        from ocrmac import ocrmac

        def _ocr(img_path: str):
            res = ocrmac.OCR(img_path, language_preference=["zh-Hans", "en-US"]).recognize()
            return [r[0] for r in res]

        return _ocr

    from rapidocr_onnxruntime import RapidOCR

    _r = RapidOCR()

    def _ocr(img_path: str):
        res, _ = _r(img_path)
        return [line[1] for line in res] if res else []

    return _ocr


def _load_engine():
    global _engine, _unavailable
    if _engine is not None or _unavailable:
        return _engine
    feature = "kb.ocr_mac" if platform.system() == "Darwin" else "kb.ocr"
    for attempt in range(2):
        try:
            _engine = _build_engine()
            return _engine
        except ImportError:
            if attempt == 0 and _lazy_install(feature):
                continue
            _unavailable = True
            logger.warning("OCR 引擎不可用，图片型内容将无法提取（不影响文本层）")
            return None
        except Exception as exc:
            _unavailable = True
            logger.warning("OCR 引擎初始化失败: %s", exc)
            return None


def available() -> bool:
    return _load_engine() is not None


def ocr_image(img_path: str):
    """OCR 一张图片，返回文本行列表；引擎不可用或失败时返回 []。"""
    engine = _load_engine()
    if engine is None:
        return []
    try:
        return engine(img_path)
    except Exception as exc:
        logger.warning("OCR 失败 %s: %s", img_path, exc)
        return []
