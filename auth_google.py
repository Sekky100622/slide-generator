"""
Google 認証スクリプト（初回のみ実行）
Presentations + Drive スコープを取得
"""
import json
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

SCOPES = [
    'https://www.googleapis.com/auth/presentations',
    'https://www.googleapis.com/auth/drive',
]
CLIENT_SECRET = '/Users/sekiyan/.config/gws/client_secret.json'

flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET, SCOPES)
creds = flow.run_local_server(port=8080)

token_data = {
    "token": creds.token,
    "refresh_token": creds.refresh_token,
    "client_id": creds.client_id,
    "client_secret": creds.client_secret,
}

print("\n✅ 認証成功！以下をRenderの GOOGLE_TOKEN_JSON に設定してください:\n")
print(json.dumps(token_data))

with open('.env', 'r') as f:
    env = f.read()

import re
if 'GOOGLE_TOKEN_JSON=' in env:
    env = re.sub(r'GOOGLE_TOKEN_JSON=.*', f'GOOGLE_TOKEN_JSON={json.dumps(token_data)}', env)
else:
    env += f'\nGOOGLE_TOKEN_JSON={json.dumps(token_data)}\n'

with open('.env', 'w') as f:
    f.write(env)

print("✅ .env にも保存しました")
