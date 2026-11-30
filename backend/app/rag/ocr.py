"""扫描版 PDF OCR：PyMuPDF 把每页渲染成图片 → PaddleOCR 识别 → 拼接全文。
只在 Celery worker 中被调用；paddleocr 是延迟导入的，Web 进程不会加载它。"""

from functools import lru_cache

import numpy as np
import pymupdf
from loguru import logger

RENDER_DPI = 150  # 识别效果与速度的折中
MAX_OCR_PAGES = 30  # 页数上限：防止一份 500 页的扫描件把 worker 占用几个小时

# 无参函数 + lru_cache：第一次调用后把结果缓存起来，相当于“进程级懒加载单例”
@lru_cache(maxsize=1)
def _get_ocr():
    """每个进程只初始化一次（加载模型约 30 秒）。"""
    from paddleocr import PaddleOCR  # 延迟导入
    
    logger.info("初始化 PaddleOCR ...")
    return PaddleOCR(
        lang="ch",  # 中英文混合
        use_doc_orientation_classify=False,  # 关闭文档方向分类、扭曲矫正：PDF 渲染出来的页面都是正的
        use_doc_unwarping=False,
        use_textline_orientation=False,  # 关闭文本行方向分类：同理，省掉一个模型，更快
    )
    
def _render_pages(data: bytes) -> list[np.ndarray]:
    """把 PDF 前 MAX_OCR_PAGES 页渲染成 numpy 图像数组（高 × 宽 × RGB），供 OCR 识别。"""

    images = []
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for page in list(doc)[:MAX_OCR_PAGES]:
            # 把这一页"拍照"，得到一个像素图对象, dpi 表示每英寸的像素数
            pix = page.get_pixmap(dpi=RENDER_DPI)
            # samples 是连续的原始像素字节；frombuffer 零拷贝转数组，再 reshape 成 (高, 宽, 通道数)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            images.append(img[:, :, :3] if pix.n == 4 else img)  # 去掉 alpha 通道
    return images

def ocr_pdf(data: bytes) -> str:
    """对扫描版 PDF 逐页 OCR，页与页之间用空行分隔；由 parser.extract_text 在判定为扫描件时调用。"""
    
    ocr = _get_ocr()
    pages: list[str] = []
    for i, img in enumerate(_render_pages(data), start=1):
        # predict 支持批量输入，返回列表；这里每次只传一张图，所以取 [0]
        result = ocr.predict(img)[0]
        pages.append("\n".join(result["rec_texts"]))
        logger.info("OCR 第 {} 页完成，{} 行", i, len(result["rec_texts"]))
    return "\n\n".join(p for p in pages if p)  # 跳过没识别出文字的空白页
    