"""Bounded JSON array iteration, including roots with large unrelated arrays."""
import json


class Reader:
    def __init__(self,stream,maximum=32*1024*1024):
        self.stream=stream;self.buffer='';self.position=0;self.eof=False;self.decoder=json.JSONDecoder();self.maximum=maximum

    def fill(self):
        self.buffer=self.buffer[self.position:];self.position=0
        value=self.stream.read(65536)
        if value:self.buffer+=value
        else:self.eof=True
        if len(self.buffer)>self.maximum:raise ValueError('Single JSON value exceeds the metadata budget')

    def peek(self):
        while True:
            while self.position<len(self.buffer) and self.buffer[self.position].isspace():self.position+=1
            if self.position<len(self.buffer):return self.buffer[self.position]
            if self.eof:raise ValueError('Unexpected end of metadata')
            self.fill()

    def take(self,character):
        if self.peek()!=character:raise ValueError('Unexpected metadata structure')
        self.position+=1

    def value(self):
        self.peek()
        while True:
            try:value,end=self.decoder.raw_decode(self.buffer,self.position)
            except json.JSONDecodeError:
                if self.eof:raise
                self.fill();continue
            if end==len(self.buffer) and not self.eof:
                self.fill();continue
            if end<len(self.buffer) and self.buffer[end] not in ' \t\r\n,:]}':
                if self.eof:raise ValueError('Invalid scalar boundary in metadata')
                self.fill();continue
            self.position=end;return value

    def skip(self,depth=0):
        if depth>64:raise ValueError('Metadata nesting exceeds budget')
        char=self.peek()
        if char=='[':
            self.take('[')
            while self.peek()!=']':
                self.skip(depth+1)
                if self.peek()==',':self.take(',')
                else:break
            self.take(']')
        elif char=='{':
            self.take('{')
            while self.peek()!='}':
                self.value();self.take(':');self.skip(depth+1)
                if self.peek()==',':self.take(',')
                else:break
            self.take('}')
        else:self.value()


def array_items(path,key):
    with open(path,encoding='utf-8') as stream:
        reader=Reader(stream);reader.take('{')
        while reader.peek()!='}':
            name=reader.value();reader.take(':')
            if name==key:
                reader.take('[')
                while reader.peek()!=']':
                    yield reader.value()
                    if reader.peek()==',':reader.take(',')
                    else:break
                reader.take(']');return
            reader.skip()
            if reader.peek()==',':reader.take(',')
            else:break
    raise ValueError('Required metadata array was not found')
