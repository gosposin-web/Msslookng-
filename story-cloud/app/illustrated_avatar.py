"""Versioned, seed-based drawings of fictional adult characters.

No external service, photo collection, model or identity data is used. A seed
keeps its drawing across retries; a new generation uses fresh random entropy.
Keep draw1 rendering stable: a later design belongs under a new prefix.
"""
import hashlib
import io
import random
import re

from PIL import Image, ImageDraw

IDENTIFIER = re.compile(r'draw1_[0-9a-f]{32}')
PALETTES = (
    ('#E4D9F5', '#C0ACDD', '#655083', '#D6B2A2'),
    ('#BDE5E0', '#77BDB3', '#254F59', '#E3B66F'),
    ('#F5D6C9', '#D89A86', '#68475D', '#B5CCD4'),
    ('#C5D8F2', '#8DAFCF', '#344A79', '#D9A397'),
    ('#E5E8B8', '#B4BB82', '#4E6155', '#DBAD91'),
    ('#EFC8D8', '#CE8FAB', '#69455D', '#C8B2DF'),
    ('#F0DAA9', '#D5B97D', '#496579', '#CB8C78'),
    ('#D6E4E7', '#92B7C0', '#375A65', '#D29E92'),
)
SKINS = (('#F4C8AB','#DDA88D'),('#DDAE8B','#BF8D70'),
         ('#C78E68','#A87452'),('#9D694F','#80503D'),
         ('#EAC3B1','#C99D8E'),('#B37A58','#945B40'))
HAIR = ('#302C36','#47312C','#6D4536','#9C6746','#C9A06A','#523747','#292B31','#A25339')


def _rgb(value):
    return tuple(bytes.fromhex(value.removeprefix('#')))


def _mix(a, b, amount):
    return tuple(round(x+(y-x)*amount) for x,y in zip(_rgb(a),_rgb(b)))


def render(identifier):
    """Return a fixed-size PNG, or reject before allocating a canvas."""
    if not isinstance(identifier,str) or not IDENTIFIER.fullmatch(identifier):
        raise ValueError('Unknown drawing identifier')
    seed=bytes.fromhex(identifier[6:])
    rng=random.Random(int.from_bytes(hashlib.sha256(seed).digest(),'big'))
    background,shade,coat,accent=rng.choice(PALETTES)
    skin,skin_shadow=rng.choice(SKINS)
    hair=rng.choice(HAIR)
    image=Image.new('RGB',(1024,1024))
    draw=ImageDraw.Draw(image)

    def line(points,fill,width=1):
        draw.line([(round(x*2),round(y*2)) for x,y in points],fill=fill,width=max(1,round(width*2)),joint='curve')

    def oval(box,fill,outline=None,width=1):
        draw.ellipse(tuple(round(x*2) for x in box),fill=fill,outline=outline,width=max(1,round(width*2)))

    def shape(start,segments,fill):
        points=[start];a=start
        for b,c,d in segments:
            for step in range(1,25):
                t=step/24;u=1-t
                points.append((u*u*u*a[0]+3*u*u*t*b[0]+3*u*t*t*c[0]+t*t*t*d[0],
                               u*u*u*a[1]+3*u*u*t*b[1]+3*u*t*t*c[1]+t*t*t*d[1]))
            a=d
        draw.polygon([(round(x*2),round(y*2)) for x,y in points],fill=fill)

    # Soft tonal background, with a different ornamental composition per seed.
    for y in range(1024):
        draw.line((0,y,1024,y),fill=_mix(background,shade,.16+.28*y/1023))
    halo_x=256+rng.randint(-22,22)
    oval((halo_x-204,39,halo_x+204,447),background)
    for index,value in enumerate(seed):
        x=36+(index%4)*19;y=92+(index//4)*29
        radius=3+(value%5)
        oval((x-radius,y-radius,x+radius,y+radius),_mix(shade,coat,.2+.6*(value/255)))
    ring_x=rng.randint(392,444);ring_y=rng.randint(90,180)
    oval((ring_x-34,ring_y-34,ring_x+34,ring_y+34),None,accent,2)
    line([(390,378),(452,378)],shade,2)
    line([(421,347),(421,409)],shade,2)

    # Long hair, neck and tailored shoulders keep the character clearly adult.
    cx=256+rng.randint(-12,12);top=88+rng.randint(-10,10)
    face_w=rng.randint(68,79);chin=321+rng.randint(-9,9)
    hair_style=rng.randrange(4)
    hair_w=face_w+37+rng.randint(-4,8)
    shape((cx-hair_w,top+105),[
        ((cx-hair_w-12,top-29),(cx+hair_w+6,top-48),(cx+hair_w,top+100)),
        ((cx+hair_w-1,244),(cx+hair_w+10,345),(cx+hair_w+20,382)),
        ((cx+50,404),(cx-73,407),(cx-hair_w-19,379)),
        ((cx-hair_w-3,321),(cx-hair_w+6,261),(cx-hair_w,top+105))],hair)
    oval((cx-face_w-9,206,cx-face_w+15,251),skin_shadow)
    oval((cx+face_w-15,206,cx+face_w+9,251),skin_shadow)
    shape((cx-29,285),[
        ((cx-29,315),(cx-28,338),(cx-45,352)),
        ((cx-17,380),(cx+20,380),(cx+45,352)),
        ((cx+28,334),(cx+28,310),(cx+29,285)),
        ((cx+8,302),(cx-8,302),(cx-29,285))],skin_shadow)
    shape((cx-46,344),[
        ((cx-105,359),(cx-159,366),(cx-175,512)),
        ((cx-70,536),(cx+73,536),(cx+177,512)),
        ((cx+159,372),(cx+109,360),(cx+46,344)),
        ((cx+30,383),(cx-24,390),(cx-46,344))],coat)
    shape((cx-41,350),[
        ((cx-17,371),(cx+18,372),(cx+41,350)),
        ((cx+25,399),(cx+17,444),(cx,489)),
        ((cx-16,445),(cx-30,397),(cx-41,350))],accent)
    line([(cx-48,350),(cx-74,391),(cx-40,411),(cx-52,425),(cx-7,503)],_mix(coat,background,.33),2)
    line([(cx+48,350),(cx+74,391),(cx+40,411),(cx+52,425),(cx+7,503)],_mix(coat,background,.33),2)

    # A softly angular face rather than a photograph or a childlike round head.
    shape((cx-face_w,top+82),[
        ((cx-face_w-3,top+16),(cx+face_w+1,top+15),(cx+face_w,top+84)),
        ((cx+face_w+5,249),(cx+50,chin-12),(cx+9,chin)),
        ((cx+2,chin+3),(cx-3,chin+3),(cx-10,chin)),
        ((cx-52,chin-14),(cx-face_w-5,249),(cx-face_w,top+82))],skin)
    if rng.random()<.75:
        oval((cx-face_w+12,241,cx-face_w+43,257),_mix(skin,'#CB7680',.25))
        oval((cx+face_w-43,241,cx+face_w-12,257),_mix(skin,'#CB7680',.25))
    eye_y=210+rng.randint(-4,5);eye_gap=rng.randint(29,35)
    eye_color=rng.choice(('#45635D','#694C3F','#4F5974','#3D3437'))
    for direction in (-1,1):
        ex=cx+direction*eye_gap
        shape((ex-15,eye_y),[
            ((ex-5,eye_y-8),(ex+6,eye_y-8),(ex+15,eye_y)),
            ((ex+6,eye_y+5),(ex-6,eye_y+5),(ex-15,eye_y))],'#F9ECE4')
        oval((ex-4,eye_y-5,ex+5,eye_y+5),eye_color)
        oval((ex-1,eye_y-3,ex+2,eye_y+3),'#302C34')
        oval((ex,eye_y-3,ex+2,eye_y-1),'#FFF9F2')
        line([(ex-15,eye_y),(ex-7,eye_y-5),(ex+6,eye_y-5),(ex+15,eye_y)],hair,1.3)
        brow_y=eye_y-20-rng.randrange(3)
        line([(ex-16,brow_y+3),(ex-5,brow_y),(ex+7,brow_y+1),(ex+15,brow_y+4)],hair,2.4)
    line([(cx+1,221),(cx-4,246),(cx+4,249),(cx+9,246)],skin_shadow,1.3)
    lip=rng.choice(('#A9565F','#B9656F','#98595D','#B16C68'))
    mouth_y=276+rng.randint(-3,4)
    shape((cx-20,mouth_y),[
        ((cx-10,mouth_y-1),(cx-8,mouth_y-6),(cx,mouth_y-3)),
        ((cx+7,mouth_y-6),(cx+11,mouth_y-1),(cx+20,mouth_y)),
        ((cx+8,mouth_y+11),(cx-7,mouth_y+11),(cx-20,mouth_y))],lip)
    line([(cx-15,mouth_y+1),(cx,mouth_y+2),(cx+15,mouth_y+1)],_mix(lip,hair,.25),.8)

    # Several distinct silhouettes, varied parting and simple gold jewellery.
    if hair_style==0:
        shape((cx-face_w-12,top+122),[
            ((cx-face_w-30,top+11),(cx+16,top-16),(cx+face_w+12,top+39)),
            ((cx+face_w+15,top+73),(cx+face_w+10,top+99),(cx+face_w+3,top+119)),
            ((cx+44,top+61),(cx-10,top+70),(cx-33,top+29)),
            ((cx-42,top+63),(cx-56,top+102),(cx-face_w-12,top+122))],hair)
    elif hair_style==1:
        shape((cx-face_w-14,top+128),[
            ((cx-face_w-10,top-28),(cx+face_w+35,top-32),(cx+face_w+13,top+99)),
            ((cx+42,top+81),(cx+8,top+55),(cx-2,top+33)),
            ((cx-14,top+82),(cx-35,top+118),(cx-face_w-14,top+128))],hair)
    elif hair_style==2:
        for direction in (-1,1):
            for i in range(6):
                x=cx+direction*(face_w+8+rng.randint(-2,10));y=top+66+i*37
                oval((x-25,y-22,x+25,y+27),hair)
        shape((cx-face_w-13,top+91),[
            ((cx-face_w-22,top-25),(cx+face_w+15,top-25),(cx+face_w+11,top+91)),
            ((cx+43,top+71),(cx+8,top+49),(cx-9,top+33)),
            ((cx-35,top+79),(cx-52,top+87),(cx-face_w-13,top+91))],hair)
    else:
        oval((cx-62,top-31,cx+62,top+71),hair)
        shape((cx-face_w-13,top+102),[
            ((cx-face_w-25,top-7),(cx+face_w+22,top-11),(cx+face_w+12,top+103)),
            ((cx+51,top+62),(cx+11,top+51),(cx-1,top+28)),
            ((cx-20,top+64),(cx-48,top+92),(cx-face_w-13,top+102))],hair)
        oval((cx+58,top+71,cx+67,top+80),accent)
    highlight=_mix(hair,background,.23)
    line([(cx-face_w-6,top+112),(cx-face_w-12,245),(cx-face_w-4,315)],highlight,2)
    if rng.random()<.8:
        for direction in (-1,1):
            ex=cx+direction*(face_w+1)
            oval((ex-5,249,ex+5,266),None,'#E0BE79',2)
    oval((cx-3,379,cx+3,385),'#E0BE79')
    line([(cx-23,369),(cx,381),(cx+23,369)],'#D8BB83',1.2)
    output=io.BytesIO()
    image.save(output,'PNG',optimize=False)
    return output.getvalue()
