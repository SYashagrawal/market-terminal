import getpass, requests
key=getpass.getpass('Bot token (hidden): ')
try:
    r=requests.get('https://api.telegram.org/bot'+key+'/getUpdates',timeout=15).json()
    chats={str(x['message']['chat']['id']) for x in r.get('result',[]) if x.get('message',{}).get('chat',{}).get('type')=='private'}
    print('Private chat IDs:', ', '.join(sorted(chats)) or 'No chat found. Send /start to your bot first.')
except Exception: print('Unable to read updates. Check token and connection.')
