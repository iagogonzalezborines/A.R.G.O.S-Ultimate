"""Deterministic speech-only numeric rendering. Public text and identifiers are retained."""
import re
from datetime import date
EN='zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
ES='cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco veintiséis veintisiete veintiocho veintinueve'.split()

def integer(value,language):
 n=int(value);es=language=='es';small=ES if es else EN
 if n<0:return ('menos ' if es else 'minus ')+integer(-n,language)
 if n<len(small):return small[n]
 if n<100:
  tens=('cero diez veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa'.split() if es else 'zero ten twenty thirty forty fifty sixty seventy eighty ninety'.split())[n//10]
  return tens+((' y ' if es else ' ')+small[n%10] if n%10 else '')
 if n<1000:
  hundreds=('cero ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos'.split()[n//100] if es else small[n//100]+' hundred')
  if es and n==100:return 'cien'
  return hundreds+(' '+integer(n%100,language) if n%100 else '')
 if n<1000000:
  head=('mil' if n//1000==1 else integer(n//1000,language)+' mil') if es else integer(n//1000,language)+' thousand'
  return head+(' '+integer(n%1000,language) if n%1000 else '')
 if n<1000000000:
  head=('un millón' if n//1000000==1 else integer(n//1000000,language)+' millones') if es else integer(n//1000000,language)+' million'
  return head+(' '+integer(n%1000000,language) if n%1000000 else '')
 return ' '.join(small[int(c)] for c in str(n))

def parts(value,language):
 value=value.replace(' ','');decimal=',' if language=='es' else '.';group='.' if language=='es' else ','
 if decimal in value and group in value:
  decimal='.' if value.rfind('.')>value.rfind(',') else ',';group=',' if decimal=='.' else '.'
  value=value.replace(group,'')
 elif group in value:
  if re.fullmatch(r'-?\d{1,3}(?:'+re.escape(group)+r'\d{3})+',value):value=value.replace(group,'')
  else:decimal=group
 values=value.split(decimal,1)
 return values[0],values[1] if len(values)>1 else ''

def number(value,language):
 whole,fraction=parts(value,language);small=ES if language=='es' else EN
 if len(whole.lstrip('-'))>12:return value
 # Leading zeroes are identifiers, not a quantity to silently round away.
 if fraction and not fraction.isdigit():return value
 if len(whole)>1 and whole.startswith('0'):head=' '.join(small[int(c)] for c in whole)
 else:head=(('menos ' if language=='es' else 'minus ') if whole.startswith('-') and int(whole)==0 else '')+integer(whole,language)
 return head+((' coma ' if language=='es' else ' point ')+' '.join(small[int(c)] for c in fraction) if fraction else '')

NUM=r'-?\d+(?:[.,]\d+)*'
def normalize(text,language='en'):
 language='es' if language=='es' else 'en';saved={}
 def protect(value):
  key=chr(0xF000+len(saved));saved[key]=value;return key
 def version(match):
  prefix,value=match.groups();separator=' punto ' if language=='es' else ' dot '
  return protect(prefix+separator.join(number(c,language) for c in value.split('.')))
 text=re.sub(r'(?i)\b((?:version|versión|v)\s*)(\d+(?:\.\d+){1,3})(?![\w.])',version,text)
 def iso(match):
  y,m,d=map(int,match.groups())
  try:date(y,m,d)
  except ValueError:return protect(match[0])
  months=('enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre'.split() if language=='es' else 'January February March April May June July August September October November December'.split())
  return protect(integer(d,language)+(' de ' if language=='es' else ' ')+months[m-1]+(' de ' if language=='es' else ' ')+integer(y,language))
 text=re.sub(r'(?<![\w-])(\d{4})-(\d{2})-(\d{2})(?![\w-])',iso,text)
 def clock(match):
  hour,minute=map(int,match.groups())
  if hour>23 or minute>59:return protect(match[0])
  return protect(integer(hour,language)+(' y ' if language=='es' else ' ')+(('oh ' if language=='en' and 0<minute<10 else '')+integer(minute,language)))
 text=re.sub(r'(?<![\w:])(\d{1,2}):(\d{2})(?![\w:])',clock,text)
 def money(symbol,value,suffix):
  unit=symbol or suffix;whole,fraction=parts(value,language)
  if len(whole.lstrip('-'))>12:return protect((symbol or '')+value+(' '+suffix if suffix else ''))
  es=language=='es';units={'€':('euro','euros'),'euros':('euro','euros'),'euro':('euro','euros'),'$':('dólar','dólares') if es else ('dollar','dollars'),'£':('libra','libras') if es else ('pound','pounds')}
  names=units.get(unit.lower(),('euro','euros'));head=integer(whole,language)
  if es:head=re.sub(r'\buno$','un',head)
  if len(fraction)==2:
   cents=int(fraction);out=head+' '+names[int(abs(int(whole))!=1)]
   if cents:out+=(' con ' if es else ' and ')+integer(cents,language)+(' céntimo' if es else ' cent')+('s' if cents!=1 else '')
  else:out=number(value,language)+' '+names[int(abs(int(whole))!=1 or bool(fraction))]
  return protect(out)
 # One pattern handles prefix symbols and an explicit euro suffix; no guessed currency.
 text=re.sub(r'(?<![\w.-])(?:([€$£])\s*('+NUM+r')|('+NUM+r')\s*(euros?))(?!\w)',lambda m:money(m[1],m[2] or m[3],m[4]),text)
 text=re.sub(r'(?<![\w./-])('+NUM+r')(?![\w/-]|\.\d)',lambda m:number(m[1],language),text)
 text=re.sub(r'\s*%', ' por ciento' if language=='es' else ' percent',text)
 for key,value in saved.items():text=text.replace(key,value)
 return text

def duration_limit(text):
 return min(180,max(6,2+max(len(text.split())*.9,len(text)/9)))

def semantic_boundary(text,minimum=100):
 for match in re.finditer(r'[.!?][\"”]?\s+',text):
  if not minimum<=match.end()<=400:continue
  prefix=text[:match.end()].rstrip(' \t\n\"”')
  if re.search(r'(?i)(?:\b(?:mr|mrs|ms|dr|prof|sr|sra|etc|vs)|e\.g|i\.e|p\.ej|u\.s|u\.k)\.$',prefix):continue
  if re.search(r'\b[A-Za-z]\.$',prefix):continue
  return match.end()
