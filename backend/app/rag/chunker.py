"""递归切片：优先按标题 → 段落 → 句子切分，最后才按字符硬切。"""

import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter

CHUNK_SIZE = 600  # 每块最多 600 个字符（按 len() 计，不是 token）
CHUNK_OVERLAP = 100  # 相邻块重叠的字符数
MIN_CHUNK_LEN = 10  # 短于 10 个字符的块（孤立标点、残句）没有检索价值，直接丢弃

# ⚠️ 顺序就是优先级：从“粗”到“细”。
# 常见错误是写成 ### → ## → #，层级是反的：会先按三级标题切，把一级标题下的完整章节打散
# 最后的 "" 表示按单个字符硬切，是保证每块都不超过 CHUNK_SIZE 的兜底
SEPARATORS = ["\n# ", "\n## ", "\n### ", "\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]

# 模块级单例：切片器无状态，创建一次反复用
_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,  # 相邻块重叠 100 字：避免一句话被切断后两边都不完整
    separators=SEPARATORS,
    keep_separator="start",  # 分隔符保留在下一块的开头 → 标题和它的正文留在同一块
)

def split_text(text: str) -> list[str]:
    """切片 + 过滤过短的块 + 按内容去重（保持原有顺序）。"""
    
    seen: set[str] = set()  # 已出现过的块的“指纹”，用来判断重复（set 查找是 O(1)，类似 JS 的 Set）
    chunks: list[str] = []  # 最终结果；用 list 按顺序追加，保证块的顺序和原文一致（chunk_index 依赖它）
    for chunk in _splitter.split_text(text):  # 切片器先切出原始块列表，这里逐块过滤
        # 去首尾空白：切片器默认（strip_whitespace=True）已经做过，这里是保险，
        # 保证“内容相同、只差首尾空白”的块算出同一个哈希，能被去重
        chunk = chunk.strip()
        if len(chunk) < MIN_CHUNK_LEN:
            continue  # 太短的块（如单独的 "。"、"## 技能"）向量化后语义很弱，只会干扰检索，直接跳过
        # 用哈希做去重键（集合里存短摘要而不是长文本）；这里只为去重，不涉及安全，SHA-1 足够
        # encode()：哈希函数只接受字节，先把字符串按 UTF-8 转成 bytes；hexdigest() 得到 40 位十六进制字符串
        digest = hashlib.sha1(chunk.encode()).hexdigest()
        if digest not in seen:
            # 第一次出现才保留；PDF 每页重复的页眉页脚、简历里复制粘贴的段落会在这里被去掉，
            # 避免同一段话入库多次，检索时前几名全是它、挤掉其他有用的内容
            seen.add(digest)
            chunks.append(chunk)
    return chunks
        
