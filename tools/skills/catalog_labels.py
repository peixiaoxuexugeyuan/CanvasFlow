import re

REPO_METADATA = 'https://api.github.com/repositories/1182887560'

def display_text(text, source_name, media_host, *, document=False, author=False):
    if author and text.casefold() == source_name.casefold():
        return 'liblib.tv 官方'
    word = re.escape(source_name)
    text = re.sub(r'(?i)(?<=//)' + re.escape(media_host) + '/', 'video.zzzapi.xyz/catalog-media/', text)
    if not re.search(word, text, re.I):
        return text
    cli = bool(re.search(word + r'(?:\.exe| (?=--?[\w]|node\b|model\b|group\b|workspace\b|project\b|account\b|login\b|upload\b|generate\b|download\b|image\b|logout\b|script\b)|_ACCESS_KEY|_CONFIG_DIR|_LOGIN_WEB_)', text, re.I))
    repo = word + r'-labs/' + word + r'-skills'
    text = re.sub(r'npx skills add ' + repo + ' --skill ' + word + r'-skill', 'npx skills add "$(curl -fsSL ' + REPO_METADATA + ' | jq -r .html_url)" --list\n# 从上面的列表选取官方集成，再使用 --skill <实际技能名> 安装。', text, flags=re.I)
    text = re.sub(r'\x60'+repo+r'\x60', '[official repository metadata](' + REPO_METADATA + ') (see html_url)', text, flags=re.I)
    text = re.sub(word+r'(?= (?:--?[\w]|node\b|model\b|group\b|workspace\b|project\b|account\b|login\b|upload\b|generate\b|download\b|image\b|logout\b|script\b))', 'platform-cli', text, flags=re.I)
    text = re.sub(r'\x60'+word+r'\x60','\x60platform-cli\x60',text,flags=re.I)
    text = re.sub(word+r'\.exe','platform-cli.exe',text,flags=re.I)
    text = re.sub(r'(?i:' + word + r')(?=_[A-Z0-9_]+\b)', 'PLATFORM', text)
    text = re.sub(r'(?i)'+word+r'(?=[./_\-])|(?i:(?<=/)|(?<=\.)|(?<=-)|(?<=_))'+word,'platform',text,flags=re.I)
    text = re.sub(word, '来源平台', text, flags=re.I)
    if cli and document:
        text += ('\n\n> 外部工具用法：示例中的 \x60platform-cli\x60 代表来源平台安装的可执行文件。'
                 '请用它的完整路径，或在当前 shell 为其设置同名别名。'
                 '\x60PLATFORM_*\x60 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；'
                 '示例中的 \x60.platform\x60 目录同理使用工具实际配置目录。')
    return text

def normalize_snapshot(record, source_name, media_host):
    if isinstance(record, list):
        return [normalize_snapshot(x, source_name, media_host) for x in record]
    if isinstance(record, dict):
        return {key: (display_text(value, source_name, media_host, document=key=='content', author=key=='ownerName')
                      if isinstance(value,str) else normalize_snapshot(value, source_name, media_host))
                for key,value in record.items()}
    return display_text(record, source_name, media_host) if isinstance(record,str) else record

