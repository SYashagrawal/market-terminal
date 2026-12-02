"""Run locally; never commit credentials. Paste only the request_token from redirect."""
import getpass,hashlib,requests,webbrowser
from urllib.parse import urlencode
key=input('Kite API key: ').strip(); secret=getpass.getpass('Kite API secret: ')
url='https://kite.zerodha.com/connect/login?'+urlencode({'v':3,'api_key':key}); print(url);webbrowser.open(url)
token=getpass.getpass('Request token from redirect: ').strip(); checksum=hashlib.sha256((key+token+secret).encode()).hexdigest()
r=requests.post('https://api.kite.trade/session/token',headers={'X-Kite-Version':'3'},data={'api_key':key,'request_token':token,'checksum':checksum},timeout=20);r.raise_for_status();print('KITE_ACCESS_TOKEN (keep private):',r.json()['data']['access_token'])
