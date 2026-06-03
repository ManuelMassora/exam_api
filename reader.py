"""
Leitor de Folha de Respostas - Exame Integrado v3
Adaptado para uso como módulo de serviço da API.
"""

import cv2
import numpy as np
import os

try:
    import pytesseract
    from PIL import Image
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False

# ---------------------------------------------------------------------------
# Combinações de disciplinas
# ---------------------------------------------------------------------------
COMBINACOES = [
    ("Matemática III", "Geografia II"),
    ("Matemática II",  "Desenho"),
    ("Matemática III", "Química II"),
    ("Português I",    "História"),
    ("Biologia II",    "Física II"),
    ("Matemática I",   "Física I"),
    ("Português III",  "Geografia I"),
    ("Biologia I",     "Química I"),
    ("Matemática II",  "Português II"),
]
DISCIPLINAS_1 = [p[0] for p in COMBINACOES]
DISCIPLINAS_2 = [p[1] for p in COMBINACOES]
ALTERNATIVAS  = ["A", "B", "C", "D", "E"]

REG = {
    "fraude":    (0.640, 0.010, 0.840, 0.095),
    "nome":      (0.278, 0.210, 0.970, 0.250),
    "codigo":    (0.014, 0.488, 0.270, 0.548),
    "exame":     (0.017, 0.684, 0.500, 0.871),
    "resp_esq":  (0.284, 0.280, 0.560, 0.965),
    "resp_dir":  (0.517, 0.280, 0.920, 0.965),
}

ESQ_CX_A_A  = 336.77
ESQ_CX_A_B  = 0.03526
ESQ_STEP_A  = 123.76
ESQ_STEP_B  = 0.004063
ESQ_CY_Q1   = 173
ESQ_CY_Q40  = 2894

DIR_X_START   = 1840
DIR_Y_START   = 1328
DIR_A_ABS     = 2050
DIR_STEP_ABS  = 172
DIR_CY_Q41    = 1370
DIR_CY_Q80    = 4370

EX_Y0_FRAC = 0.068
EX_LH_FRAC = 0.090
EX_D1_CX   = 0.186
EX_D2_CX   = 0.848

COD_NCOLS = 10
COD_NROWS = 10

THR_BLOB    = 120
THR_BOLHA   = 0.08
THR_GAP     = 0.03
THR_CONT_W  = (25, 220)
THR_CONT_H  = (8, 60)
THR_CONT_AR = (0.8, 7.0)
THR_CONT_AREA = 250


def carregar_de_bytes(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Não foi possível decodificar a imagem")
    return img


def normalizar(img: np.ndarray, largura: int = 3560) -> np.ndarray:
    h, w = img.shape[:2]
    if w == largura:
        return img
    return cv2.resize(img, (largura, int(h * largura / w)), interpolation=cv2.INTER_LINEAR)


def crop(img: np.ndarray, reg: tuple) -> np.ndarray:
    h, w = img.shape[:2]
    x1, y1 = int(reg[0]*w), int(reg[1]*h)
    x2, y2 = int(reg[2]*w), int(reg[3]*h)
    return img[max(0,y1):min(h,y2), max(0,x1):min(w,x2)]


def mascara_tinta(img_bgr: np.ndarray) -> np.ndarray:
    hsv  = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    m1 = cv2.inRange(hsv, (90, 40, 5), (140, 255, 180))
    _, m2 = cv2.threshold(gray, 75, 255, cv2.THRESH_BINARY_INV)
    mask = cv2.bitwise_or(m1, m2)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=2)
    return mask


def dark_score(gray: np.ndarray, cy: int, cx: int, rw: int = 22, rh: int = 18) -> float:
    H, W = gray.shape
    sub  = gray[max(0,cy-rh):min(H,cy+rh), max(0,cx-rw):min(W,cx+rw)]
    return float(np.sum(sub < THR_BLOB) / sub.size) if sub.size > 0 else 0.0


def ajustar_mediana(scores: list) -> list:
    med = float(np.median(scores))
    return [s - med for s in scores]


def escolher(scores: list, limiar: float = THR_BOLHA, gap: float = THR_GAP):
    if not scores:
        return None
    ord_i = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    top_i, top_v = ord_i[0], scores[ord_i[0]]
    seg_v = scores[ord_i[1]] if len(ord_i) > 1 else 0.0
    if top_v >= limiar and (top_v - seg_v) >= gap:
        return top_i
    return None


def detectar_bolhas(roi_bgr: np.ndarray) -> list:
    mask = mascara_tinta(roi_bgr)
    contornos, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    bolhas = []
    for c in contornos:
        bx, by, bw, bh = cv2.boundingRect(c)
        ar = bw / max(bh, 1)
        if (THR_CONT_W[0] <= bw <= THR_CONT_W[1] and
                THR_CONT_H[0] <= bh <= THR_CONT_H[1] and
                THR_CONT_AR[0] <= ar <= THR_CONT_AR[1] and
                bw * bh >= THR_CONT_AREA):
            bolhas.append((bx + bw//2, by + bh//2, bw, bh))
    return bolhas


def ler_fraude_ausente(img: np.ndarray) -> dict:
    roi  = crop(img, REG["fraude"])
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape
    x1 = int(W * 0.55)

    def score_faixa(y0f, y1f):
        sub = gray[int(H*y0f):int(H*y1f), x1:]
        return float(np.sum(sub < 90) / sub.size) if sub.size > 0 else 0.0

    return {
        "fraude":  bool(score_faixa(0.18, 0.50) > 0.04),
        "ausente": bool(score_faixa(0.52, 0.88) > 0.04),
    }


def ler_nome(img: np.ndarray) -> str:
    if not TESSERACT_AVAILABLE:
        return "OCR não disponível"
    roi  = crop(img, REG["nome"])
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    _, bin_img = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    pil  = Image.fromarray(bin_img)
    texto = pytesseract.image_to_string(pil, config="--psm 7 -l por+eng").strip()
    for pfx in ["Nome Completo", "NOME COMPLETO", "Nome:", "NOME:"]:
        if texto.upper().startswith(pfx.upper()):
            texto = texto[len(pfx):].strip(": ").strip()
    return texto


def ler_codigo(img: np.ndarray) -> str:
    roi  = crop(img, REG["codigo"])
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape
    cw, ch = W / COD_NCOLS, H / COD_NROWS

    codigo = []
    for col in range(COD_NCOLS):
        cx = int((col + 0.5) * cw)
        scores = []
        for row in range(COD_NROWS):
            cy = int((row + 0.5) * ch)
            scores.append(dark_score(gray, cy, cx, rw=int(cw*0.38), rh=int(ch*0.40)))
        adj = ajustar_mediana(scores)
        dig = escolher(adj, limiar=THR_GAP, gap=THR_GAP)
        codigo.append(str(dig) if dig is not None else "?")

    return "".join(codigo)


def ler_disciplinas(img: np.ndarray) -> dict:
    roi  = crop(img, REG["exame"])
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape
    n = len(COMBINACOES)
    y0   = int(H * EX_Y0_FRAC)
    lh   = H * EX_LH_FRAC
    cx_d1 = int(W * EX_D1_CX)
    cx_d2 = int(W * EX_D2_CX)

    sc1, sc2 = [], []
    for i in range(n):
        cy = int(y0 + (i + 0.5) * lh)
        sc1.append(dark_score(gray, cy, cx_d1, rw=18, rh=14))
        sc2.append(dark_score(gray, cy, cx_d2, rw=18, rh=14))

    adj1 = ajustar_mediana(sc1)
    adj2 = ajustar_mediana(sc2)
    idx1 = escolher(adj1, limiar=0.03, gap=0.03)
    idx2 = escolher(adj2, limiar=0.03, gap=0.03)

    return {
        "disciplina_1": DISCIPLINAS_1[idx1] if idx1 is not None else None,
        "disciplina_2": DISCIPLINAS_2[idx2] if idx2 is not None else None,
    }


def _cx_A_esq(cy: float) -> float:
    return ESQ_CX_A_A + ESQ_CX_A_B * cy

def _step_esq(cy: float) -> float:
    return ESQ_STEP_A + ESQ_STEP_B * cy

def _alt_de_cx_esq(cx_b: int, cy_b: int) -> int:
    cxA = _cx_A_esq(cy_b)
    stX = _step_esq(cy_b)
    dists = [abs(cx_b - (cxA + i * stX)) for i in range(5)]
    return int(np.argmin(dists))


def ler_resp_esq(img: np.ndarray) -> dict:
    roi  = crop(img, REG["resp_esq"])
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    step_y = (ESQ_CY_Q40 - ESQ_CY_Q1) / 39

    bolhas = detectar_bolhas(roi)
    bolhas = [(cx, cy, bw, bh) for cx, cy, bw, bh in bolhas
              if cx > int(_cx_A_esq(cy) - _step_esq(cy) * 0.6)]

    res_contorno = {}
    for cx_b, cy_b, bw, bh in bolhas:
        q = round((cy_b - ESQ_CY_Q1) / step_y) + 1
        q = max(1, min(40, q))
        alt_i = _alt_de_cx_esq(cx_b, cy_b)
        cxA = _cx_A_esq(cy_b); stX = _step_esq(cy_b)
        dist = abs(cx_b - (cxA + alt_i * stX))
        if q not in res_contorno or dist < res_contorno[q][1]:
            res_contorno[q] = (alt_i, dist)

    respostas = {}
    for q in range(1, 41):
        if q in res_contorno:
            respostas[str(q)] = ALTERNATIVAS[res_contorno[q][0]]
        else:
            cy = int(ESQ_CY_Q1 + (q - 1) * step_y)
            cxA = int(_cx_A_esq(cy))
            stX = int(_step_esq(cy))
            scores = [dark_score(gray, cy, cxA + i*stX) for i in range(5)]
            adj    = ajustar_mediana(scores)
            idx    = escolher(adj, limiar=THR_BOLHA, gap=THR_GAP)
            respostas[str(q)] = ALTERNATIVAS[idx] if idx is not None else None

    return respostas


def ler_resp_dir(img: np.ndarray) -> dict:
    h, w = img.shape[:2]
    roi  = crop(img, REG["resp_dir"])
    gray_roi = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)

    roi_x1 = int(REG["resp_dir"][0] * w)
    roi_y1 = int(REG["resp_dir"][1] * h)

    def abs_to_roi(x_abs, y_abs):
        return x_abs - roi_x1, y_abs - roi_y1

    cx_cols = [abs_to_roi(DIR_A_ABS + i * DIR_STEP_ABS, 0)[0] for i in range(5)]

    cy_Q41_roi = DIR_CY_Q41 - roi_y1
    step_y = (DIR_CY_Q80 - DIR_CY_Q41) / 39

    bolhas = detectar_bolhas(roi)
    min_cx = cx_cols[0] - int(DIR_STEP_ABS * 0.6)
    bolhas = [(cx, cy, bw, bh) for cx, cy, bw, bh in bolhas if cx > min_cx]

    res_contorno = {}
    for cx_b, cy_b, bw, bh in bolhas:
        cy_abs = cy_b + roi_y1
        q = round((cy_abs - DIR_CY_Q41) / step_y) + 41
        q = max(41, min(80, q))
        dists = [abs(cx_b - c) for c in cx_cols]
        alt_i = int(np.argmin(dists))
        dist  = dists[alt_i]
        if q not in res_contorno or dist < res_contorno[q][1]:
            res_contorno[q] = (alt_i, dist)

    respostas = {}
    for q in range(41, 81):
        if q in res_contorno:
            respostas[str(q)] = ALTERNATIVAS[res_contorno[q][0]]
        else:
            cy_abs = DIR_CY_Q41 + (q - 41) * step_y
            cy_roi = int(cy_abs - roi_y1)
            scores = [dark_score(gray_roi, cy_roi, c) for c in cx_cols]
            adj    = ajustar_mediana(scores)
            idx    = escolher(adj, limiar=THR_BOLHA, gap=THR_GAP)
            respostas[str(q)] = ALTERNATIVAS[idx] if idx is not None else None

    return respostas


def processar_imagem(data: bytes) -> dict:
    """Ponto de entrada principal para a API."""
    img = normalizar(carregar_de_bytes(data))

    fa   = ler_fraude_ausente(img)
    nome = ler_nome(img)
    cod  = ler_codigo(img)
    disc = ler_disciplinas(img)
    r1   = ler_resp_esq(img)
    r2   = ler_resp_dir(img)

    return {
        "fraude":           fa["fraude"],
        "ausente":          fa["ausente"],
        "nome_completo":    nome,
        "codigo_candidato": cod,
        "exame_integrado": {
            "disciplina_1": disc["disciplina_1"],
            "disciplina_2": disc["disciplina_2"],
        },
        "respostas": {
            "disciplina_1": r1,
            "disciplina_2": r2,
        },
    }
