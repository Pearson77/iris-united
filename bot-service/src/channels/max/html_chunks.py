"""Keep formatting tags and character references intact at message boundaries."""
from html.parser import HTMLParser


class _Chunks(HTMLParser):
    def __init__(self, limit):
        super().__init__(convert_charrefs=False)
        self.limit, self.chunks, self.stack = limit, [], []
        self.current, self.has_text = '', False

    def closers(self):
        return ''.join(f'</{tag}>' for tag, _ in reversed(self.stack))

    def flush(self):
        if self.has_text:
            self.chunks.append(self.current + self.closers())
            self.current = ''.join(markup for _, markup in self.stack)
            self.has_text = False

    def atom(self, value):
        if len(self.current) + len(value) + len(self.closers()) > self.limit:
            self.flush()
        if len(self.current) + len(value) + len(self.closers()) > self.limit:
            raise ValueError('Форматирование сообщения превышает размер фрагмента')
        self.current += value
        self.has_text = True

    def handle_starttag(self, tag, attrs):
        markup = self.get_starttag_text()
        if tag in {'br','hr','img','input','meta','link','wbr'}:
            self.atom(markup)
            return
        reserve = len(self.closers()) + len(f'</{tag}>')
        if len(self.current) + len(markup) + reserve > self.limit:
            self.flush()
        if len(self.current) + len(markup) + reserve > self.limit:
            raise ValueError('Форматирование сообщения превышает размер фрагмента')
        self.current += markup
        self.stack.append((tag,markup))

    def handle_startendtag(self, tag, attrs):
        self.atom(self.get_starttag_text())

    def handle_endtag(self, tag):
        if tag not in [name for name,_ in self.stack]:
            return
        while self.stack:
            name,_ = self.stack.pop()
            self.current += f'</{name}>'
            if name == tag:
                break

    def handle_data(self, data):
        while data:
            capacity = self.limit - len(self.current) - len(self.closers())
            if capacity <= 0:
                self.flush()
                capacity = self.limit - len(self.current) - len(self.closers())
                if capacity <= 0:
                    raise ValueError('Форматирование сообщения превышает размер фрагмента')
            self.current += data[:capacity]
            self.has_text = True
            data = data[capacity:]
            if data:
                self.flush()

    def handle_entityref(self, name):
        self.atom('&'+name+';')

    def handle_charref(self, name):
        self.atom('&#'+name+';')


def split_html(text, limit):
    parser = _Chunks(limit)
    parser.feed(text)
    parser.close()
    if parser.has_text or not parser.chunks:
        parser.chunks.append(parser.current + parser.closers())
    return parser.chunks
