"""Build self-contained, editable director presentations from trusted local media."""
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import zipfile


STYLE = """*{box-sizing:border-box}html,body{height:100%;margin:0;background:#101010;color:#fbfaf5;font:clamp(13px,1.55vw,30px)/1.46 system-ui,sans-serif}main{height:100%;display:grid;place-items:center}section{position:relative;width:min(100vw,177.77vh);aspect-ratio:16/9;padding:5% 6% 4%;background:#191918;overflow:hidden;display:flex;flex-direction:column}section[hidden]{display:none}header{display:flex;justify-content:flex-end;color:#c0bcb5;font-size:.72em;min-height:1em}h1{font-size:2.5em;line-height:1.12;margin:.15em 0 .45em}p{white-space:pre-wrap;margin:.4em 0;overflow:auto}article{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:1em;flex:1;min-height:0;align-items:center}img,video,audio{width:100%;height:100%;min-height:0;object-fit:contain}audio{max-height:3em}footer{display:flex;justify-content:space-between;margin-top:.7em;color:#bbb;font-size:.65em}button{color:inherit;background:transparent;border:1px solid #777;border-radius:5px;padding:0 .6em;margin-left:.5em;cursor:pointer}@media print{main{display:block;height:auto}section,section[hidden]{display:flex;width:100vw;break-after:page}button{display:none}@page{size:landscape;margin:0}}"""
PLAYER = """const slides=Array.from(document.querySelectorAll('section'));let n=0;function show(i){n=Math.max(0,Math.min(slides.length-1,i));slides.forEach((el,j)=>{el.hidden=j!==n;if(el.hidden)el.querySelectorAll('video,audio').forEach(x=>x.pause())});location.hash=String(n+1)}document.addEventListener('click',e=>{if(e.target.dataset.step)show(n+Number(e.target.dataset.step))});document.addEventListener('keydown',e=>{if(e.target.matches('video,audio,button'))return;if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();show(e.key==='Home'?0:e.key==='End'?slides.length-1:n+(e.key==='ArrowLeft'?-1:1))}});window.addEventListener('hashchange',()=>show((Number(location.hash.slice(1))||1)-1));show((Number(location.hash.slice(1))||1)-1);"""


def build(directory, title, slides, studio, resolve):
    if not isinstance(slides,list) or not 1 <= len(slides) <= 48:
        raise ValueError('请提供 1–48 页导演提案')
    files, sections = {}, []
    total = 0
    title = escape(str(title).strip()[:160])
    if not title:
        raise ValueError('请填写提案名称')
    for number, slide in enumerate(slides, 1):
        if not isinstance(slide,dict) or not str(slide.get('title') or '').strip():
            raise ValueError('每页需要标题')
        refs = slide.get('mediaNodeIds', [])
        if not isinstance(refs,list) or len(refs)>4:
            raise ValueError('每页至多放四个素材节点')
        media = []
        for node_id in refs:
            if not isinstance(node_id,str):
                raise ValueError('素材节点 ID 无效')
            kind, path = resolve(node_id)
            if kind not in ('image','video','audio') or path.suffix.lower() not in {
                '.png','.jpg','.jpeg','.webp','.gif','.mp4','.webm','.mov','.wav','.mp3','.m4a','.ogg','.flac','.aac'}:
                raise ValueError('该素材格式无法在离线提案中播放')
            if path not in files:
                total += path.stat().st_size
                if total>512*1024**2:
                    raise ValueError('所选提案素材超过 512 MB，请减少素材')
                files[path] = f'assets/{len(files)+1:02}{path.suffix.lower()}'
            tag='img' if kind=='image' else kind
            attrs='alt=""' if kind=='image' else 'controls preload="metadata"'
            media.append(f'<{tag} {attrs} src="{files[path]}">'+('' if tag=='img' else f'</{tag}>'))
        head=escape(str(slide['title'])[:160]); body=escape(str(slide.get('text') or '')[:2000])
        sections.append(f'<section><header>{escape(str(studio or "")[:80])}</header><h1>{head}</h1><article>{"".join(media)}</article><p>{body}</p>'
                        f'<footer>Director Treatment<span>{number} / {len(slides)} <button aria-label="上一页" data-step="-1">←</button>'
                        '<button aria-label="下一页" data-step="1">→</button></span></footer></section>')
    page = ('<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{title}</title><link rel="stylesheet" href="style.css"><main>{"".join(sections)}</main><script src="slides.js"></script></html>')
    directory.mkdir(parents=True,exist_ok=True)
    digest=sha256((page+STYLE+PLAYER+json.dumps([p.name for p in files])).encode()).hexdigest()
    target=directory/(digest+'.zip')
    if not target.is_file():
        with NamedTemporaryFile(dir=directory,delete=False,suffix='.tmp') as temp:
            path=Path(temp.name)
        try:
            with zipfile.ZipFile(path,'w') as archive:
                for filename, text in [('index.html',page),('style.css',STYLE),('slides.js',PLAYER)]:
                    archive.writestr(filename,text,compress_type=zipfile.ZIP_DEFLATED)
                for media_path, name in files.items():
                    archive.write(media_path, name)
            os.replace(path,target)
        finally:
            path.unlink(missing_ok=True)
    return digest, len(files)
