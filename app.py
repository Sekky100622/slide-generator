import os
import json
import logging
from dotenv import load_dotenv
from flask import Flask, request, jsonify, render_template_string

from groq import Groq
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

load_dotenv()

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)

groq_client = Groq(api_key=os.environ['GROQ_API_KEY'])


# --- Google Slides ---

def get_slides_service():
    token_json = os.environ.get('GOOGLE_TOKEN_JSON', '')
    if not token_json:
        return None
    token_data = json.loads(token_json)
    creds = Credentials(
        token=token_data.get('token'),
        refresh_token=token_data.get('refresh_token'),
        token_uri='https://oauth2.googleapis.com/token',
        client_id=token_data.get('client_id'),
        client_secret=token_data.get('client_secret'),
        scopes=['https://www.googleapis.com/auth/presentations',
                'https://www.googleapis.com/auth/drive'],
    )
    try:
        creds.refresh(Request())
    except Exception as e:
        logging.error(f"Token refresh failed: {e}")
        return None
    return build('slides', 'v1', credentials=creds)


def get_drive_service():
    token_json = os.environ.get('GOOGLE_TOKEN_JSON', '')
    if not token_json:
        return None
    token_data = json.loads(token_json)
    creds = Credentials(
        token=token_data.get('token'),
        refresh_token=token_data.get('refresh_token'),
        token_uri='https://oauth2.googleapis.com/token',
        client_id=token_data.get('client_id'),
        client_secret=token_data.get('client_secret'),
        scopes=['https://www.googleapis.com/auth/presentations',
                'https://www.googleapis.com/auth/drive'],
    )
    try:
        creds.refresh(Request())
    except Exception as e:
        logging.error(f"Token refresh failed: {e}")
        return None
    return build('drive', 'v3', credentials=creds)


# --- Groq でスライド構成を生成 ---

SLIDE_PROMPT = """あなたはプレゼンテーション資料の専門家です。
以下のテキストをもとに、プレゼンスライドの構成をJSON形式で出力してください。

ルール:
- slides は配列で、各要素は title（スライドタイトル）と points（箇条書き、最大5個）を持つ
- 最初のスライドは表紙（title のみ、subtitle も持つ）
- 最後のスライドはまとめ
- スライド枚数は {slide_count} 枚前後
- 日本語で出力
- JSON以外は出力しない

出力形式:
{{
  "presentation_title": "プレゼンタイトル",
  "slides": [
    {{"type": "cover", "title": "タイトル", "subtitle": "サブタイトル"}},
    {{"type": "content", "title": "スライドタイトル", "points": ["ポイント1", "ポイント2"]}},
    {{"type": "summary", "title": "まとめ", "points": ["まとめ1", "まとめ2"]}}
  ]
}}
"""

def generate_slide_structure(text: str, slide_count: int = 10) -> dict:
    prompt = SLIDE_PROMPT.format(slide_count=slide_count)
    response = groq_client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": text},
        ],
        max_tokens=2048,
    )
    raw = response.choices[0].message.content.strip()
    logging.info(f"[Groq output] {raw[:200]}")

    # JSON抽出
    import re
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if m:
        return json.loads(m.group())
    return json.loads(raw)


# --- Google Slides 作成 ---

# カラーテーマ（プロフェッショナル）
THEME = {
    "navy":       {"red": 0.082, "green": 0.173, "blue": 0.322},  # #152C52 深紺
    "navy_light": {"red": 0.118, "green": 0.247, "blue": 0.447},  # #1E3F72 やや明るい紺
    "blue":       {"red": 0.227, "green": 0.498, "blue": 0.949},  # #3A7FF2 鮮やかブルー
    "white":      {"red": 1.0,   "green": 1.0,   "blue": 1.0},
    "off_white":  {"red": 0.969, "green": 0.973, "blue": 0.984},  # #F7F8FB ほぼ白
    "dark":       {"red": 0.133, "green": 0.157, "blue": 0.196},  # #222832 濃いグレー
    "gray":       {"red": 0.42,  "green": 0.45,  "blue": 0.51},   # ミディアムグレー
    "light_blue": {"red": 0.792, "green": 0.882, "blue": 0.996},  # #CAEFFE 薄いブルー
    "gold":       {"red": 0.988, "green": 0.773, "blue": 0.180},  # #FCCA2E ゴールド
}


def rgb(c):
    return {"rgbColor": c}


def create_presentation(structure: dict) -> str:
    service = get_slides_service()
    drive = get_drive_service()
    if not service or not drive:
        raise Exception("Google認証に失敗しました")

    title = structure.get("presentation_title", "プレゼンテーション")
    slides_data = structure.get("slides", [])

    # プレゼンテーション作成
    prs = service.presentations().create(body={"title": title}).execute()
    prs_id = prs["presentationId"]

    # デフォルトの空スライドを削除
    existing_slides = prs.get("slides", [])
    requests = []
    for s in existing_slides:
        requests.append({"deleteObject": {"objectId": s["objectId"]}})

    # スライドを追加
    for i, slide in enumerate(slides_data):
        slide_id = f"slide_{i}"
        requests.append({
            "createSlide": {
                "insertionIndex": i,
                "objectId": slide_id,
                "slideLayoutReference": {"predefinedLayout": "BLANK"},
            }
        })

    service.presentations().batchUpdate(
        presentationId=prs_id, body={"requests": requests}
    ).execute()

    # 各スライドにコンテンツを追加
    requests = []
    for i, slide in enumerate(slides_data):
        slide_id = f"slide_{i}"
        slide_type = slide.get("type", "content")

        if slide_type == "cover":
            requests += _build_cover_slide(slide_id, slide)
        elif slide_type == "summary":
            requests += _build_summary_slide(slide_id, slide)
        else:
            requests += _build_content_slide(slide_id, slide, slide_num=i)

    service.presentations().batchUpdate(
        presentationId=prs_id, body={"requests": requests}
    ).execute()

    # 誰でも閲覧可能にする
    drive.permissions().create(
        fileId=prs_id,
        body={"role": "reader", "type": "anyone"},
    ).execute()

    url = f"https://docs.google.com/presentation/d/{prs_id}/edit"
    logging.info(f"Created: {url}")
    return url


def _emu(pt):
    """ポイント → EMU変換"""
    return int(pt * 12700)


def _bg_rect(slide_id, obj_id, color, x=0, y=0, w=720, h=405):
    return [
        {
            "createShape": {
                "objectId": obj_id,
                "shapeType": "RECTANGLE",
                "elementProperties": {
                    "pageObjectId": slide_id,
                    "size": {"width": {"magnitude": _emu(w), "unit": "EMU"},
                             "height": {"magnitude": _emu(h), "unit": "EMU"}},
                    "transform": {"scaleX": 1, "scaleY": 1,
                                  "translateX": _emu(x), "translateY": _emu(y), "unit": "EMU"},
                },
            }
        },
        {
            "updateShapeProperties": {
                "objectId": obj_id,
                "shapeProperties": {
                    "shapeBackgroundFill": {"solidFill": {"color": rgb(color)}},
                    "outline": {"propertyState": "NOT_RENDERED"},
                },
                "fields": "shapeBackgroundFill,outline",
            }
        },
    ]


def _text_box(slide_id, obj_id, text, x, y, w, h, font_size, bold=False, color=None, align="START"):
    if color is None:
        color = THEME["dark"]
    return [
        {
            "createShape": {
                "objectId": obj_id,
                "shapeType": "TEXT_BOX",
                "elementProperties": {
                    "pageObjectId": slide_id,
                    "size": {"width": {"magnitude": _emu(w), "unit": "EMU"},
                             "height": {"magnitude": _emu(h), "unit": "EMU"}},
                    "transform": {"scaleX": 1, "scaleY": 1,
                                  "translateX": _emu(x), "translateY": _emu(y), "unit": "EMU"},
                },
            }
        },
        {
            "insertText": {
                "objectId": obj_id,
                "text": text,
            }
        },
        {
            "updateTextStyle": {
                "objectId": obj_id,
                "style": {
                    "fontSize": {"magnitude": font_size, "unit": "PT"},
                    "bold": bold,
                    "foregroundColor": {"opaqueColor": {"rgbColor": color}},
                    "fontFamily": "Noto Sans JP",
                },
                "fields": "fontSize,bold,foregroundColor,fontFamily",
            }
        },
        {
            "updateParagraphStyle": {
                "objectId": obj_id,
                "style": {"alignment": align},
                "fields": "alignment",
            }
        },
    ]


def _build_cover_slide(slide_id, slide):
    reqs = []
    # ベース背景（深紺）
    reqs += _bg_rect(slide_id, f"{slide_id}_bg", THEME["navy"])
    # 右下の装飾ブロック（やや明るい紺）
    reqs += _bg_rect(slide_id, f"{slide_id}_deco1", THEME["navy_light"], x=420, y=200, w=300, h=205)
    # 左の縦アクセントバー（ゴールド）
    reqs += _bg_rect(slide_id, f"{slide_id}_bar", THEME["gold"], x=60, y=110, w=6, h=120)
    # ゴールドの横ライン（細め）
    reqs += _bg_rect(slide_id, f"{slide_id}_hline", THEME["gold"], x=60, y=237, w=220, h=2)
    # タイトル
    reqs += _text_box(slide_id, f"{slide_id}_title",
                      slide.get("title", ""), x=78, y=112, w=580, h=110,
                      font_size=34, bold=True, color=THEME["white"], align="START")
    # サブタイトル
    subtitle = slide.get("subtitle", "")
    if subtitle:
        reqs += _text_box(slide_id, f"{slide_id}_sub",
                          subtitle, x=78, y=248, w=380, h=40,
                          font_size=14, color=THEME["light_blue"], align="START")
    # 右下アクセントブロック内のデコ（ブルー小矩形）
    reqs += _bg_rect(slide_id, f"{slide_id}_deco2", THEME["blue"], x=600, y=340, w=120, h=4)
    return reqs


def _build_content_slide(slide_id, slide, slide_num=None):
    reqs = []
    # 背景（ほぼ白）
    reqs += _bg_rect(slide_id, f"{slide_id}_bg", THEME["off_white"])
    # 上部 ナビゲーションバー（深紺）
    reqs += _bg_rect(slide_id, f"{slide_id}_topbar", THEME["navy"], x=0, y=0, w=720, h=56)
    # タイトルテキスト
    reqs += _text_box(slide_id, f"{slide_id}_title",
                      slide.get("title", ""), x=24, y=8, w=640, h=42,
                      font_size=22, bold=True, color=THEME["white"], align="START")
    # タイトルバー右端のブルーアクセント
    reqs += _bg_rect(slide_id, f"{slide_id}_title_accent", THEME["blue"], x=680, y=0, w=40, h=56)
    # 左アクセントバー（ブルー）
    reqs += _bg_rect(slide_id, f"{slide_id}_lbar", THEME["blue"], x=40, y=72, w=4, h=290)
    # 箇条書き本文
    points = slide.get("points", [])
    if points:
        bullet_text = "\n\n".join(f"  {p}" for p in points)
        reqs += _text_box(slide_id, f"{slide_id}_body",
                          bullet_text, x=56, y=76, w=610, h=282,
                          font_size=17, color=THEME["dark"], align="START")
    # 下部フッターライン
    reqs += _bg_rect(slide_id, f"{slide_id}_footer", THEME["navy"], x=0, y=390, w=720, h=15)
    # スライド番号
    if slide_num is not None:
        reqs += _text_box(slide_id, f"{slide_id}_num",
                          str(slide_num), x=670, y=391, w=40, h=14,
                          font_size=8, color=THEME["light_blue"], align="START")
    return reqs


def _build_summary_slide(slide_id, slide):
    reqs = []
    # 背景（深紺）
    reqs += _bg_rect(slide_id, f"{slide_id}_bg", THEME["navy"])
    # 上部ゴールドバー
    reqs += _bg_rect(slide_id, f"{slide_id}_topbar", THEME["gold"], x=0, y=0, w=720, h=8)
    # 右側装飾ブロック（やや明るい紺）
    reqs += _bg_rect(slide_id, f"{slide_id}_deco", THEME["navy_light"], x=520, y=60, w=200, h=345)
    # タイトル
    reqs += _text_box(slide_id, f"{slide_id}_title",
                      slide.get("title", "まとめ"), x=40, y=20, w=460, h=50,
                      font_size=26, bold=True, color=THEME["gold"], align="START")
    # タイトル下のブルーライン
    reqs += _bg_rect(slide_id, f"{slide_id}_tline", THEME["blue"], x=40, y=72, w=200, h=3)
    # 箇条書き
    points = slide.get("points", [])
    if points:
        bullet_text = "\n\n".join(f"→  {p}" for p in points)
        reqs += _text_box(slide_id, f"{slide_id}_body",
                          bullet_text, x=40, y=90, w=460, h=290,
                          font_size=16, color=THEME["white"], align="START")
    return reqs


# --- Web UI ---

HTML = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>スライド自動生成</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Helvetica Neue', sans-serif; background: #f0f4f8; min-height: 100vh; display: flex; align-items: center; justify-content: center; }
  .card { background: white; border-radius: 12px; padding: 40px; width: 100%; max-width: 640px; box-shadow: 0 4px 24px rgba(0,0,0,0.08); }
  h1 { font-size: 22px; color: #213568; margin-bottom: 8px; }
  p.sub { color: #888; font-size: 13px; margin-bottom: 28px; }
  label { font-size: 13px; color: #555; display: block; margin-bottom: 6px; }
  textarea { width: 100%; border: 1px solid #ddd; border-radius: 8px; padding: 12px; font-size: 14px; resize: vertical; outline: none; transition: border 0.2s; }
  textarea:focus { border-color: #213568; }
  select { width: 100%; border: 1px solid #ddd; border-radius: 8px; padding: 10px 12px; font-size: 14px; outline: none; margin-bottom: 24px; }
  button { width: 100%; background: #213568; color: white; border: none; border-radius: 8px; padding: 14px; font-size: 16px; cursor: pointer; transition: background 0.2s; }
  button:hover { background: #2d4a8a; }
  button:disabled { background: #aaa; cursor: not-allowed; }
  .result { margin-top: 24px; padding: 16px; background: #e8f0fe; border-radius: 8px; display: none; }
  .result a { color: #213568; font-weight: bold; word-break: break-all; }
  .error { margin-top: 16px; color: #c00; font-size: 13px; display: none; }
  .spinner { display: none; text-align: center; margin-top: 16px; color: #888; font-size: 13px; }
</style>
</head>
<body>
<div class="card">
  <h1>スライド自動生成</h1>
  <p class="sub">テキストや知識を入力するだけで、Googleスライドを自動生成します。</p>

  <label>内容・テキスト</label>
  <textarea id="text" rows="8" placeholder="セミナーの内容、知識、メモなどを貼り付けてください..."></textarea>

  <label style="margin-top:16px;">スライド枚数</label>
  <select id="count">
    <option value="8">8枚</option>
    <option value="10" selected>10枚</option>
    <option value="12">12枚</option>
    <option value="15">15枚</option>
  </select>

  <button id="btn" onclick="generate()">スライドを生成する</button>
  <div class="spinner" id="spinner">⏳ 生成中です。しばらくお待ちください...</div>
  <div class="error" id="error"></div>
  <div class="result" id="result">
    ✅ 生成完了！<br>
    <a id="link" href="#" target="_blank"></a>
  </div>
</div>

<script>
async function generate() {
  const text = document.getElementById('text').value.trim();
  if (!text) { alert('テキストを入力してください'); return; }

  const btn = document.getElementById('btn');
  btn.disabled = true;
  document.getElementById('spinner').style.display = 'block';
  document.getElementById('result').style.display = 'none';
  document.getElementById('error').style.display = 'none';

  try {
    const res = await fetch('/generate', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ text, slide_count: parseInt(document.getElementById('count').value) })
    });
    const data = await res.json();
    if (data.url) {
      const link = document.getElementById('link');
      link.href = data.url;
      link.textContent = data.url;
      document.getElementById('result').style.display = 'block';
    } else {
      document.getElementById('error').textContent = data.error || 'エラーが発生しました';
      document.getElementById('error').style.display = 'block';
    }
  } catch(e) {
    document.getElementById('error').textContent = 'サーバーエラーが発生しました';
    document.getElementById('error').style.display = 'block';
  } finally {
    btn.disabled = false;
    document.getElementById('spinner').style.display = 'none';
  }
}
</script>
</body>
</html>"""


@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/generate", methods=["POST"])
def generate():
    data = request.get_json()
    text = data.get("text", "").strip()
    slide_count = data.get("slide_count", 10)

    if not text:
        return jsonify({"error": "テキストを入力してください"}), 400

    try:
        structure = generate_slide_structure(text, slide_count)
        logging.info(f"[Structure] {json.dumps(structure, ensure_ascii=False)[:300]}")
        url = create_presentation(structure)
        return jsonify({"url": url})
    except Exception as e:
        logging.error(f"Error: {e}")
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    app.run(debug=True, port=5002)
