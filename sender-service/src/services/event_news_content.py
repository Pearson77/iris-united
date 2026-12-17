"""Literal editorial report and bounded photo MIME for one fixed news address."""
from email import policy
from html import escape
from io import BytesIO
from pathlib import PurePath
import warnings
from src.services.email_transport import build_message

RECIPIENT='solovev_aa@mirea.ru'
RAW_LIMIT=50*1024*1024
MESSAGE_LIMIT=42_000_000


def report_body(job):
    title=str(job['title']).strip();text=str(job['text']).strip()
    if not 5<=len(title)<=300 or not 20<=len(text)<=20000:
        raise ValueError('Некорректные исправленные текст или заголовок')
    changes=job.get('changes') or ['Исправлений не потребовалось.']
    if not isinstance(changes,list) or len(changes)>100 or any(not isinstance(x,str) or len(x)>1000 for x in changes):
        raise ValueError('Некорректный отчёт об исправлениях')
    report='<p><b>Отчёт о проверке текста</b></p><ul>'+''.join('<li>'+escape(x)+'</li>'for x in changes)+'</ul>'
    paragraphs=''.join('<p>'+escape(p).replace('\n','<br>')+'</p>'for p in text.replace('\r\n','\n').split('\n\n') if p.strip())
    return report+'<p><b>'+escape(title)+'</b></p>'+paragraphs


def jpeg_photo(attachment,edge,quality):
    from PIL import Image,ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:pass
    name,kind,data=attachment
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(BytesIO(data))as opened:
            if opened.width*opened.height>50_000_000:raise ValueError('Фотография превышает безопасное разрешение')
            image=ImageOps.exif_transpose(opened)
            image.thumbnail((edge,edge))
            if image.mode in {'RGBA','LA'} or 'transparency' in image.info:
                rgba=image.convert('RGBA');white=Image.new('RGB',rgba.size,'white');white.paste(rgba,mask=rgba.getchannel('A'));image=white
            else:image=image.convert('RGB')
            out=BytesIO();image.save(out,format='JPEG',quality=quality,optimize=True)
    encoded=out.getvalue()
    return (PurePath(name).stem+'.jpg','image/jpeg',encoded)if len(encoded)<len(data)else attachment


def prepare_message(job,attachments,*,limit=MESSAGE_LIMIT,compress=jpeg_photo):
    if job.get('recipient')!=RECIPIENT:raise ValueError('Разрешён только адрес редактора новости')
    if len(attachments)>10 or sum(len(x[2])for x in attachments)>RAW_LIMIT:
        raise ValueError('Допускается до 10 фотографий и до 50 МБ суммарно')
    content=report_body(job)
    def build(items):return build_message(recipient=RECIPIENT,subject=job['subject'],content=content,message_id=job['message_id'],attachments=items,max_message_bytes=80_000_000)
    message=build(attachments)
    if len(message.as_bytes(policy=policy.SMTP))<=limit:return message,''
    for edge,quality in [(3200,90),(2800,85),(2200,80),(1600,75)]:
        try:optimized=[compress(item,edge,quality)for item in attachments]
        except (ImportError,OSError,ValueError,Warning)as exc:
            raise ValueError('Не удалось уменьшить фото. Сохраните фотографии в JPEG и повторите подачу')from exc
        message=build(optimized)
        if len(message.as_bytes(policy=policy.SMTP))<=limit:
            return message,f'Фотографии уменьшены для почты: до {edge} пикселей, JPEG; исходники в папке мероприятия сохранены.'
    raise ValueError('Даже уменьшенные фотографии превышают размер почтового сервера')
