"""Read-only, bounded IMAP reply matching; never changes mailbox flags."""
from datetime import datetime,timedelta,UTC
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit
import imaplib,re,ssl

SENDER='iripnews@mirea.ru';EDITOR='solovev_aa@mirea.ru'
MESSAGE_ID=re.compile(r'<event-news-[0-9a-f]{32}@mirea\.ru>',re.I)
FETCH_LIMIT=2*1024*1024


def official_url(value):
    value=unescape(str(value)).strip().rstrip('.,;)')
    try:p=urlsplit(value)
    except ValueError:return None
    try:
        valid=(p.scheme=='https'and p.hostname in {'mirea.ru','www.mirea.ru'}and not p.username and not p.password
            and p.port in (None,443)and re.fullmatch(r'/news/[A-Za-z0-9_%~-]+/?',p.path)and not any(ord(c)<33 for c in value))
    except ValueError:return None
    return 'https://www.mirea.ru'+p.path if valid else None


class HtmlLinks(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True);self.values=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a':self.values.append(dict(attrs).get('href')or'')
    def handle_data(self,value):self.values.append(value)


def match_reply(raw,awaiting):
    if not raw or len(raw)>FETCH_LIMIT:return None
    message=BytesParser(policy=policy.default).parsebytes(raw)
    if len(message.get_all('From',[]))!=1 or parseaddr(str(message['From']))[1].casefold()!=EDITOR:return None
    references=' '.join(str(x)for key in ['In-Reply-To','References']for x in message.get_all(key,[]))
    ids={m.lower()for m in MESSAGE_ID.findall(references)}
    matches=[row for row in awaiting if row['message_id'].lower()in ids]
    if len(matches)!=1:return None
    values=[]
    for part in message.walk():
        if part.get_content_disposition()=='attachment' or part.get_content_type()not in {'text/plain','text/html'}:continue
        try:text=part.get_content()
        except (LookupError,ValueError,UnicodeError):continue
        if not isinstance(text,str):continue
        if part.get_content_type()=='text/html':
            parser=HtmlLinks();parser.feed(text);values.extend(parser.values)
        else:values.append(text)
    urls={url for value in values for raw_url in re.findall(r'https://[^\s<>"\']+',value)if(url:=official_url(raw_url))}
    if len(urls)!=1:return None
    row=matches[0]
    return {'job_id':row['job_id'],'message_id':row['message_id'],'url':urls.pop()}


def read_replies(password,awaiting,*,factory=imaplib.IMAP4_SSL):
    if not awaiting:return []
    client=None;found=[]
    try:
        context=ssl.create_default_context();context.minimum_version=ssl.TLSVersion.TLSv1_2
        client=factory('imap.mirea.ru',993,ssl_context=context,timeout=20)
        client.login(SENDER,password)
        if client.select('INBOX',readonly=True)[0]!='OK':return []
        since=(datetime.now(UTC)-timedelta(days=90)).strftime('%d-%b-%Y')
        status,values=client.uid('SEARCH',None,'FROM','"'+EDITOR+'"','SINCE',since)
        if status!='OK'or not values or not isinstance(values[0],bytes):return []
        identifiers=values[0].split()[-500:]
        for uid in reversed(identifiers):
            if not uid.isdigit():continue
            status,parts=client.uid('FETCH',uid,f'(BODY.PEEK[]<0.{FETCH_LIMIT}>)')
            if status!='OK':continue
            chunks=[p[1]for p in parts or[]if isinstance(p,tuple)and len(p)==2 and isinstance(p[1],bytes)]
            raw=b''.join(chunks)
            if match:=match_reply(raw,awaiting):found.append(match)
        return list({(x['job_id'],x['url']):x for x in found}.values())
    except (imaplib.IMAP4.error,OSError,TimeoutError,ValueError):return []
    finally:
        if client is not None:
            try:client.logout()
            except Exception:pass
