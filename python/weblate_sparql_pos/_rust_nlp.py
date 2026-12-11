class TokenPos:
    text: str
    pos: str
    score: float

class SegmentAnalysis:
    tokens: list[TokenPos]

def analyze_segment(text: str, model_id: str = ...) -> SegmentAnalysis: ...
