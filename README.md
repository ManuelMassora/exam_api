# ExamScan API — Leitor de Folhas de Respostas

API REST + Frontend Web/Mobile para leitura automática de folhas de respostas
do Exame Integrado, com histórico em SQLite e dashboard visual.

---

## Estrutura

```
exam_api/
├── app.py          ← Servidor Flask (API + serve do frontend)
├── reader.py       ← Módulo OCR (baseado no script original v3)
├── requirements.txt
├── static/
│   └── index.html  ← Frontend SPA (web + mobile)
├── db/
│   └── exames.db   ← SQLite (criado automaticamente)
└── uploads/        ← Pasta de uploads temporários
```

---

## Instalação

```bash
# 1. Dependências Python
pip install -r requirements.txt

# 2. (Opcional) Tesseract para OCR do nome
sudo apt-get install tesseract-ocr tesseract-ocr-por   # Linux
brew install tesseract tesseract-lang                   # macOS

# 3. Iniciar servidor
python app.py
```

O servidor sobe em `http://0.0.0.0:5050`

---

## Endpoints da API

| Método | Rota                          | Descrição                        |
|--------|-------------------------------|----------------------------------|
| GET    | `/api/health`                 | Status da API e do leitor OCR    |
| POST   | `/api/processar`              | Envia imagem → retorna leitura   |
| GET    | `/api/leituras`               | Lista histórico (paginado)       |
| GET    | `/api/leituras/<id>`          | Detalhe de uma leitura           |
| DELETE | `/api/leituras/<id>`          | Remove leitura                   |
| GET    | `/api/estatisticas`           | Totais, fraudes, por disciplina  |
| GET    | `/api/gabaritos`              | Lista gabaritos cadastrados      |
| POST   | `/api/gabaritos`              | Cria novo gabarito               |
| DELETE | `/api/gabaritos/<id>`         | Remove gabarito                  |
| GET    | `/api/corrigir/<lid>/<gid>`   | Corrige leitura contra gabarito  |

---

## Enviar imagem (POST /api/processar)

**Multipart (recomendado):**
```bash
curl -X POST http://localhost:5050/api/processar \
  -F "imagem=@folha.jpg"
```

**Base64 JSON:**
```bash
curl -X POST http://localhost:5050/api/processar \
  -H "Content-Type: application/json" \
  -d '{"imagem_b64": "<base64>"}'
```

**Resposta:**
```json
{
  "id": "uuid",
  "criado_em": "2025-07-10T14:30:00",
  "fraude": false,
  "ausente": false,
  "nome_completo": "MANUEL JOSÉ NHANTUMBO",
  "codigo_candidato": "0123456789",
  "exame_integrado": {
    "disciplina_1": "Matemática I",
    "disciplina_2": "Física I"
  },
  "respostas": {
    "disciplina_1": {"1":"A","2":"C","3":"B",...},
    "disciplina_2": {"41":"D","42":"A",...}
  }
}
```

---

## Frontend

Acesse `http://localhost:5050` no browser ou mobile (mesmo Wi-Fi).

- **📷 Escanear** — drag & drop ou câmera do telemóvel
- **📋 Histórico** — busca por nome/código, paginação
- **📊 Estatísticas** — gráficos de disciplinas e volume diário
- **✅ Gabaritos** — cadastre respostas corretas para correcção automática

---

## Modo Demo

Se `tesseract` não estiver instalado, o OCR do nome retorna `"OCR não disponível"`.
Se uma imagem não puder ser processada, a API retorna dados simulados com `"status": "demo"`.

---

## Deploy (produção)

```bash
pip install gunicorn
gunicorn -w 2 -b 0.0.0.0:5050 "app:app"
```

Para HTTPS num servidor público, use Nginx como proxy reverso.
