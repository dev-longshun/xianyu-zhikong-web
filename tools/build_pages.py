"""生成静态教程、更新日志和下载页：python3 tools/build_pages.py。无需第三方依赖。"""
from pathlib import Path
import hashlib
import html
import json
import re
import struct
import sys

sys.dont_write_bytecode = True  # 别在 tools/ 里留 __pycache__

import seo

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = 'https://xianyu.dongeai.com'
RELEASES = json.loads((ROOT / 'content/releases.json').read_text())
LATEST = RELEASES[0]
# 视频教程清单：人维护文案，tools/sync_videos.py 从 B 站投稿回执填 auto（BV 号、时长、章节、封面）。
# 只有填过 auto（B 站已公开）的视频才生成页面。
VIDEOS = [v for v in json.loads((ROOT / 'content/videos.json').read_text()) if v.get('auto', {}).get('bvid')]
# 图文教程独立生成；对应视频公开后，可在同一个 slug 的页面补视频入口。
GUIDES_PATH = ROOT / 'content/guides.json'
GUIDES = json.loads(GUIDES_PATH.read_text()) if GUIDES_PATH.exists() else []
# 卖家经验文章：清单在 content/articles.json，正文 content/articles/<slug>.html。
# 正文里 [[图片路径 | 图片说明]] 单独一行会展开成带尺寸的截图（说明同时用作 alt 和图注，写清图里是什么）。
ARTICLES_PATH = ROOT / 'content/articles.json'
ARTICLES = json.loads(ARTICLES_PATH.read_text()) if ARTICLES_PATH.exists() else []
# 生成过的页面：(网址, 标题, 描述, 栏目)，给 llms.txt 和 sitemap 用
PAGES = []
LASTMOD = {}

# 价格页与结构化数据共用。价格与版本规则来源——基础版 19 元 / 月、高级版 29 元 / 月（作者 2026-11-02 定）；
# 年付约 8 折：基础版 178 元 / 年、高级版 278 元 / 年，年付会员可以和作者商量定制功能（作者 2026-11-20 定）。
# 账号规则见软件本体 cloud/license-server/README.md「码分两个版本」。没定的价格（季付、升级补差）不写。
# 字段：(版本, 月付价, 年付价, 适合谁, 角标, 要点)
PLANS = [
    ('基础版', '19', '178', '一台电脑管一个店铺', '', [
        '每台电脑登录 1 个闲鱼账号，两台电脑一共 2 个',
        '换账号先退出当前账号，再扫码登录新账号',
        '一份授权激活两台电脑，Mac 和 Windows 都能用',
        '全部功能：自动发货、自动回复、提醒收货、自动评价、经营数据']),
    ('高级版', '29', '278', '一台电脑管多个店铺', '多店铺选这个', [
        '每台电脑登录的闲鱼账号数量不限',
        '多个店铺在同一个客户端里，顶栏一点就切换',
        '一份授权激活两台电脑，Mac 和 Windows 都能用',
        '全部功能：自动发货、自动回复、提醒收货、自动评价、经营数据']),
]
BILLING = [
    ('按月付', '用多久买多久', [
        '软件现有的全部功能都能用，更新免费',
        '提的建议作者都会看，能做的会排进更新']),
    ('按年付', '约 8 折，还能定制功能', [
        '一次付 12 个月，比按月付省约两成',
        '可以和作者商量定制功能：你店里具体需要什么，作者单独给你做',
        '提的建议和遇到的问题，作者优先处理']),
]
# 价格页版本名 → 登记处商品编号前缀（cloud/license-server/shop.py 的 PLANS：basic-month、pro-year……）
PLAN_IDS = {'基础版': 'basic', '高级版': 'pro'}
# 退款规则（作者 2026-12-08 定）：只有激活失败才退，不支持无理由退款；拿不准的先领一天试用。购买页和价格页共用
REFUND_RULE = '只有一种情况可以退款：付款后激活码在我们这边激活失败。遇到这种情况，带上订单号进 QQ 群私聊群主，核实后全额退回。除此之外，买错版本、不会用、不想用了等情况都不退款，也不支持无理由退款。不确定软件对你有没有用，请先进 QQ 群找客服领一天高级版试用，确认后再买。'

FEATURES = ['付款后自动发货：卡密、网盘链接、文字，支持多规格和接口实时取卡', '关键词自动回复，图文一起发，买家语音自动转文字',
            '发货后自动提醒买家确认收货，有售后的单自动跳过', '确认收货后自动好评，自动求小红花',
            '一个客户端登录多个闲鱼店铺，消息集中处理', '经营数据与逐笔对账、导出', '掉线自动续登，掉线和久未回复邮件提醒']


# 资源指纹（2026-12-08）：容器给 css / js / 字体缓存一天、文件名又不带哈希，发布后老访客会拿旧文件
# （新页面配旧样式就整页走样）。所以页面里引用它们时带上内容指纹 ?v=xxx，内容一变地址就变，浏览器立刻重新下载。
# 字体地址写在 style.css 里，先给它盖指纹，再算 style.css 自己的指纹。结果只取决于文件内容，CI 重新生成能对上。
ASSET_FILES = ('style.css', 'site.css', 'site.js', 'main.js', 'buy.js')
ASSET = {}


def file_hash(name):
    return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()[:10]


def stamp_assets():
    path = ROOT / 'style.css'
    source = path.read_text()
    stamped = re.sub(r'url\("(fonts/[^"?]+\.woff2)(?:\?v=[0-9a-f]+)?"\)', lambda m: f'url("{m.group(1)}?v={file_hash(m.group(1))}")', source)
    if stamped != source:
        path.write_text(stamped)
    ASSET.update({name: f'/{name}?v={file_hash(name)}' for name in ASSET_FILES})


def esc(value):
    return html.escape(str(value), quote=True)


def nav(active):
    links = [('/', '产品介绍'), ('/pricing/', '价格'), ('/tutorials/', '使用教程'), ('/changelog/', '更新日志'), ('/download/', '下载客户端')]
    return '''<a class="skip-link" href="#content">跳到正文</a>
<nav class="nav site-nav" aria-label="主导航"><div class="nav-in">
<a class="brand" href="/"><img class="brand-mark" src="/img/logo.webp" width="26" height="26" alt="">闲鱼智控</a>
<div class="nav-links">''' + ''.join(
        f'<a href="{url}"' + (' aria-current="page"' if active == url else '') + f'>{label}</a>'
        for url, label in links
    ) + '</div><a class="btn btn-sm" href="/buy/">购买</a></div></nav>'


def footer():
    return '''<footer class="foot"><div class="wrap foot-in">
<div class="site-footer-links"><a href="/">产品介绍</a><a href="/pricing/">价格</a><a href="/tutorials/">使用教程</a><a href="/changelog/">更新日志</a><a href="/download/">下载客户端</a><a href="/buy/">在线购买</a><a href="/#buy">联系群主</a></div>
<p><b>闲鱼智控</b>　闲鱼卖家的电脑客户端</p><p class="small">© 2026 闲鱼智控　·　本软件为第三方卖家工具，与闲鱼官方无关</p>
<p class="foot-badge"><a href="https://xinquji.com" target="_blank" rel="noopener noreferrer"><img src="https://xinquji.com/badge" alt="Featured on 新趣集" style="width:200px;height:54px;" width="200" height="54" loading="lazy"></a></p></div></footer>'''


def page(url, title, desc, body, active, article=False, seo_title=None, modified=None, section='', extra=()):
    full_title = seo_title or title
    full_title += '' if '闲鱼智控' in full_title else ' · 闲鱼智控'
    schemas = [{'@context': 'https://schema.org', **seo.organization(ORIGIN)}, *extra]
    if article:
        schemas.append({'@context': 'https://schema.org', '@type': 'TechArticle', 'headline': title,
                        'description': desc, 'inLanguage': 'zh-CN', 'url': ORIGIN + url,
                        'author': seo.organization(ORIGIN), 'publisher': seo.organization(ORIGIN),
                        'about': {'@id': ORIGIN + '/#app'}, **({'dateModified': modified} if modified else {})})
        schemas.append({'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': '首页', 'item': ORIGIN + '/'},
            {'@type': 'ListItem', 'position': 2, 'name': '使用教程', 'item': ORIGIN + '/tutorials/'},
            {'@type': 'ListItem', 'position': 3, 'name': title, 'item': ORIGIN + url}]})
    faqs = seo.faqs_in(body)
    if faqs:
        schemas.append(seo.faq_schema(faqs))
    schema = seo.ld(schemas)
    output = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(full_title)}</title><meta name="description" content="{esc(desc)}"><meta name="author" content="闲鱼智控">
<link rel="canonical" href="{ORIGIN}{url}"><meta property="og:type" content="{'article' if article else 'website'}"><meta property="og:site_name" content="闲鱼智控"><meta property="og:title" content="{esc(full_title)}"><meta property="og:description" content="{esc(desc)}"><meta property="og:url" content="{ORIGIN}{url}"><meta property="og:image" content="{ORIGIN}/img/t-msg.webp">
<link rel="alternate" type="text/markdown" href="{url}index.md">{f'<meta property="article:modified_time" content="{modified}">' if modified else ''}
<link rel="stylesheet" href="{ASSET['style.css']}"><link rel="stylesheet" href="{ASSET['site.css']}"><link rel="icon" type="image/png" href="/img/favicon.png"><link rel="apple-touch-icon" href="/img/apple-touch-icon.png">{schema}</head>
<body>{nav(active)}<main id="content">{body}</main>{footer()}<script src="{ASSET['site.js']}" defer></script></body></html>
'''
    destination = ROOT / url.lstrip('/') / 'index.html'
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(output)
    destination.with_name('index.md').write_text(seo.markdown_page(output, ORIGIN, url))
    PAGES.append((url, seo_title or title, desc, section))
    if modified:
        LASTMOD[url] = modified
    return url


def head(title, desc, eyebrow, meta='', breadcrumb=False):
    crumbs = '<div class="breadcrumbs"><a href="/tutorials/">使用教程</a><span>/</span>' + esc(title) + '</div>' if breadcrumb else ''
    return f'<header class="wrap page-head">{crumbs}<p class="eyebrow">{eyebrow}</p><h1>{title}</h1><p class="lede">{desc}</p>{meta}</header>'


def inline(text):
    text = esc(text)
    text = re.sub(r'\[([^\]]+)\]\((/[^ )]+|https://[^ )]+)\)', r'<a href="\2">\1</a>', text)
    return re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', text)


def image_size(path):
    # 导入图片为 WebP；解析 VP8X / VP8 / VP8L 的固有尺寸，保留布局空间。
    raw = (ROOT / path.lstrip('/')).read_bytes()
    kind = raw[12:16]
    if kind == b'VP8X':
        return int.from_bytes(raw[24:27], 'little') + 1, int.from_bytes(raw[27:30], 'little') + 1
    if kind == b'VP8 ':
        w, h = struct.unpack('<HH', raw[26:30])
        return w & 0x3fff, h & 0x3fff
    if kind == b'VP8L':
        bits = int.from_bytes(raw[21:25], 'little')
        return (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1
    raise ValueError(f'未知图片格式：{path}')


def markdown_windows():
    """飞书导出正文只含标题、段落、链接和独立图片，按原顺序生成。"""
    source = (ROOT / 'content/tutorials/windows.md').read_text()
    parts, toc = [], []
    for paragraph in re.split(r'\n\s*\n', source.strip()):
        paragraph = paragraph.strip()
        if paragraph.startswith('# '):
            continue
        if paragraph.startswith('## '):
            title = paragraph[3:]
            anchor = f'step-{len(toc) + 1}'
            toc.append((anchor, title))
            parts.append(f'<h2 id="{anchor}">{esc(title)}</h2>')
            continue
        match = re.fullmatch(r'!\[([^\]]*)\]\(([^)]+)\)', paragraph)
        if match:
            alt, path = match.groups()
            w, h = image_size(path)
            parts.append(f'<figure class="guide-image"><a href="{esc(path)}" aria-label="放大查看：{esc(alt)}"><img src="{esc(path)}" alt="{esc(alt)}" width="{w}" height="{h}" loading="lazy" decoding="async"></a><figcaption>{esc(alt)} · 点击图片可放大</figcaption></figure>')
        else:
            parts.append('<p>' + inline(paragraph.replace('\n', ' ')) + '</p>')
    return '\n'.join(parts), toc


def article_body(body, toc, after=''):
    sidebar = '<aside class="doc-toc" aria-label="本页目录"><p>本页内容</p>' + ''.join(f'<a href="#{key}">{title}</a>' for key, title in toc) + '<a href="/tutorials/">← 全部教程</a></aside>'
    return '<div class="wrap doc-layout">' + sidebar + '<article class="doc-body">' + body + after + '''<div class="article-next"><a href="/tutorials/">← 返回教程中心</a><a href="/download/">下载客户端 →</a></div></article></div>
<dialog class="image-viewer" id="image-viewer" aria-label="教程截图大图"><button class="image-viewer-close" type="button" autofocus aria-label="关闭大图" title="关闭大图"><span aria-hidden="true">×</span></button><figure><img alt=""><figcaption></figcaption></figure></dialog>'''


def minutes(seconds):
    return f'{seconds // 60} 分 {seconds % 60} 秒'


def video_card(video):
    auto = video['auto']
    return (f'<a class="video-card" href="/tutorials/{video["slug"]}/"><img src="{auto["cover"]}" width="1200" height="675" alt="{esc(video["cover_alt"])}" loading="lazy">'
            f'<div class="video-copy"><span class="tag">视频教程 · {minutes(auto["duration"])}</span><h3>{esc(video["card_title"])}</h3>'
            f'<p>{esc(video["card_text"])}</p><span class="card-link">查看教程与 B 站视频 →</span></div></a>')


def video_page(video):
    auto, url = video['auto'], video['auto']['url']
    chapters = ''.join(f'<li><a href="{url}?t={seconds}" target="_blank" rel="noopener"><span>{stamp}</span>{esc(label)} ↗</a></li>'
                       for stamp, seconds, label in auto['chapters'])
    guide = (ROOT / 'content/tutorials' / f'{video["slug"]}.html').read_text().strip()
    article = f'''<a href="{url}" target="_blank" rel="noopener"><img src="{auto["cover"]}" width="1200" height="675" alt="在 B 站观看{esc(video["title"])}完整演示"></a><div class="actions"><a class="btn" href="{url}" target="_blank" rel="noopener">去 B 站看完整演示 ↗</a></div>
<p class="page-meta"><span>时长 {minutes(auto["duration"])}</span><span>图文摘要 + 视频章节</span></p>
{guide}
<h2 id="chapters">按章节观看</h2><p>点击章节，在 B 站打开对应时间点。</p><ul class="chapter-list">{chapters}</ul>
<div class="note"><p>{esc(video["note"])}</p></div>'''
    body = head(video['title'], video['desc'], 'Feature Guide / Video', breadcrumb=True) + article_body(article, video['toc'])
    return page(f'/tutorials/{video["slug"]}/', video['title'], video['desc'], body, '/tutorials/', True,
                seo_title=video.get('seo_title'), section='功能教程')


def guide_card(guide):
    return (f'<a class="guide-card" href="/tutorials/{guide["slug"]}/"><span class="tag">图文教程 · {guide["image_count"]} 张操作截图</span>'
            f'<h3>{esc(guide["title"])}</h3><p>{esc(guide["card_text"])}</p><span class="card-link">按步骤配置 →</span></a>')


def guide_page(guide):
    article = (ROOT / 'content/tutorials' / f'{guide["slug"]}.html').read_text()
    toc = list(guide['toc'])
    video = next((v for v in VIDEOS if v['slug'] == guide['slug']), None)
    if video:
        auto = video['auto']
        toc.append(('video', '观看操作视频'))
        chapters = ''.join(f'<li><a href="{esc(auto["url"])}?t={seconds}" target="_blank" rel="noopener"><span>{stamp}</span>{esc(label)} ↗</a></li>'
                           for stamp, seconds, label in auto['chapters'])
        article += (f'<h2 id="video">观看操作视频</h2><p>需要看连续操作过程，可以打开对应的视频演示。</p>'
                    f'<div class="actions"><a class="btn" href="{esc(auto["url"])}" target="_blank" rel="noopener">去 B 站看完整演示 ↗</a></div>'
                    + (f'<p>时长 {minutes(auto["duration"])}。点击章节可打开对应时间点。</p><ul class="chapter-list">{chapters}</ul>'
                       if chapters else f'<p>时长 {minutes(auto["duration"])}。</p>'))
    meta = f'<p class="page-meta"><span>图文教程 · {guide["image_count"]} 张操作截图</span><span>适用版本 {esc(guide["version"])}</span><span>更新于 {esc(guide["updated"])}</span></p>'
    body = head(guide['title'], guide['desc'], 'Step-by-step Guide', meta, True) + article_body(article, toc)
    return page(f'/tutorials/{guide["slug"]}/', guide['title'], guide['desc'], body, '/tutorials/', True,
                seo_title=guide.get('seo_title'), modified=guide['updated'], section='功能教程')


def figures(markup):
    def figure(match):
        path, alt = match.group(1).strip(), match.group(2).strip()
        w, h = image_size(path)
        return (f'<figure class="guide-image"><a href="{esc(path)}" aria-label="放大查看：{esc(alt)}"><img src="{esc(path)}" width="{w}" height="{h}" '
                f'loading="lazy" decoding="async" alt="{esc(alt)}"></a><figcaption>{esc(alt)} · 点击图片可放大</figcaption></figure>')
    return re.sub(r'^\[\[([^|\]]+)\|([^\]]+)\]\]$', figure, markup, flags=re.M)


def article_card(item):
    return (f'<a class="guide-card" href="/tutorials/{item["slug"]}/"><span class="tag">卖家经验</span>'
            f'<h3>{esc(item["title"])}</h3><p>{esc(item["card_text"])}</p><span class="card-link">阅读全文 →</span></a>')


def article_page(item):
    article = figures((ROOT / 'content/articles' / f'{item["slug"]}.html').read_text())
    article += '<div class="help-strip"><p>想直接试试？下载闲鱼智控，进 QQ 群私聊客服可以先领免费试用。</p><a href="/download/">下载客户端 →</a></div>'
    meta = f'<p class="page-meta"><span>卖家经验</span><span>适用版本 {esc(item["version"])}</span><span>更新于 {esc(item["updated"])}</span></p>'
    body = head(item['title'], item['desc'], 'Seller Notes', meta, True) + article_body(article, item['toc'])
    return page(f'/tutorials/{item["slug"]}/', item['title'], item['desc'], body, '/tutorials/', True,
                seo_title=item.get('seo_title'), modified=item['updated'], section='卖家经验')


def build():
    stamp_assets()
    pages = ['/']
    title = '使用教程'
    desc = '从安装激活到功能设置，按步骤开始使用闲鱼智控。图文说明与视频演示，选择适合你的方式。'
    body = head(title, desc, 'Guides & Tutorials') + '''<div class="wrap">
<section class="content-section" aria-labelledby="getting-started"><div class="section-heading"><h2 id="getting-started">先从安装开始</h2><p>第一次使用，先完成下载、安装与激活</p></div>
<div class="guide-grid"><a class="guide-card" href="/tutorials/windows/"><span class="tag">Windows · 图文教程</span><h3>安装与激活</h3><p>从浏览器下载到安装向导，再到输入激活码。11 张操作截图，跟着一步步完成。</p><span class="card-link">查看 Windows 教程 →</span></a>
<a class="guide-card" href="/tutorials/mac/"><span class="tag">Mac · 快速开始</span><h3>安装与首次使用</h3><p>适用于 Apple 芯片 Mac。下载 DMG、拖入应用程序，完成激活后开始使用。</p><span class="card-link">查看 Mac 教程 →</span></a></div></section>
''' + ('<section class="content-section" aria-labelledby="step-guides"><div class="section-heading"><h2 id="step-guides">跟着图文一步步配置</h2><p>按步骤操作，关键设置截图随时放大查看</p></div><div class="guide-grid">' + ''.join(map(guide_card, GUIDES)) + '</div></section>' if GUIDES else '') + '''
''' + ('<section class="content-section" aria-labelledby="seller-notes"><div class="section-heading"><h2 id="seller-notes">闲鱼卖家经验</h2><p>虚拟商品怎么发、话术怎么写、工具怎么挑</p></div><div class="guide-grid">' + ''.join(map(article_card, ARTICLES)) + '</div></section>' if ARTICLES else '') + '''
<section class="content-section" aria-labelledby="feature-guides"><div class="section-heading"><h2 id="feature-guides">跟着视频配置功能</h2><p>看操作过程，也看完成后的实际效果</p></div>
''' + ''.join(map(video_card, VIDEOS)) + '''</section>
<div class="help-strip"><p>安装或设置时遇到问题？可以进 QQ 群私聊客服说明具体情况。</p><a href="/#buy">联系群主 →</a></div></div>'''
    pages.append(page('/tutorials/', title, desc, body, '/tutorials/', seo_title='闲鱼自动发货、自动回复设置教程', section='安装与入门'))

    title = 'Windows 安装与激活'
    desc = '从下载安装包、完成安装，到输入激活码。按照图文步骤，完成闲鱼智控的首次安装。'
    article, toc = markdown_windows()
    article = '<div class="note"><p>适用系统：64 位 Windows 10 / 11。截图保留原教程界面，下载区域与按钮位置可能随版本调整，请以当前页面为准。</p></div>' + article
    body = head(title, desc, 'Installation / Windows', '<p class="page-meta"><span>图文教程 · 11 张操作截图</span><span>整理自原飞书安装教程</span></p>', True) + article_body(article, toc)
    pages.append(page('/tutorials/windows/', title, desc, body, '/tutorials/', True, seo_title='闲鱼智控 Windows 安装与激活教程', section='安装与入门'))

    title = 'Mac 安装与首次使用'
    desc = '下载、拖入应用程序、完成激活。适用于 Apple M 系列芯片的 Mac。'
    article = '''<div class="note"><p>系统要求：Apple 芯片（M 系列），macOS 11 及以上。暂不支持 Intel Mac，也不能安装在 iPhone 或 iPad 上。</p></div>
<h2 id="download">一、下载 Mac 安装包</h2><p>打开<a href="/download/">下载客户端</a>页面，选择「下载 Mac 版」，等待 DMG 文件下载完成。</p>
<h2 id="install">二、拖入应用程序</h2><ol><li>双击下载的 DMG 文件，打开安装窗口。</li><li>将「闲鱼智控」拖到「应用程序」文件夹。</li><li>在访达的「应用程序」中打开闲鱼智控。首次询问是否打开从互联网下载的 App 时，确认打开。</li></ol>
<h2 id="activate">三、完成激活</h2><p>可以先打开查看界面。需要登录闲鱼店铺时，点击客户端的「输入激活码」，输入自己的激活码并按提示完成激活。</p><p>输入时核对激活码是否完整，避免多余空格。尚未购买激活码，可<a href="/#buy">进 QQ 群私聊群主</a>。一份授权可以激活两台电脑。</p>
<h2 id="running">四、保持客户端运行</h2><p>闲鱼智控在电脑上运行。添加店铺后，需要电脑保持开机联网、软件保持运行，自动回复和自动发货等任务才会工作。需要长时间运行时，可在客户端设置里开启「挂机不休眠」。</p>
<p>安装完成后，可继续看<a href="/tutorials/auto-delivery/">自动发货教程</a>和<a href="/tutorials/keyword-reply/">关键词自动回复教程</a>，跟着视频配置功能。</p>'''
    body = head(title, desc, 'Installation / Mac', breadcrumb=True) + article_body(article, [('download','下载安装包'),('install','拖入应用程序'),('activate','完成激活'),('running','保持客户端运行')])
    pages.append(page('/tutorials/mac/', title, desc, body, '/tutorials/', True, seo_title='闲鱼智控 Mac 安装与首次使用', section='安装与入门'))

    pages += [guide_page(guide) for guide in GUIDES]
    pages += [article_page(item) for item in ARTICLES]
    guide_slugs = {guide['slug'] for guide in GUIDES}
    pages += [video_page(video) for video in VIDEOS if video['slug'] not in guide_slugs]

    # 价格与版本规则见文件开头的 PLANS
    title = '价格'
    desc = '两个版本功能完全一样，区别只在每台电脑能登录几个闲鱼账号。基础版 19 元一个月，高级版 29 元一个月；按年付约 8 折，还能和作者商量定制功能。'
    plans = PLANS
    plan_html = ''.join(
        f'<section class="plan{" plan-featured" if badge else ""}" aria-labelledby="plan-{n}"><div class="plan-top"><h2 id="plan-{n}">{name}</h2>'
        + (f'<span class="tag">{badge}</span>' if badge else '')
        + f'</div><p class="plan-fit">{fit}</p><p class="plan-price"><b>{price}</b> 元 / 月</p>'
        + f'<p class="plan-year">按年付 <b>{year}</b> 元 / 年<span>约 8 折</span></p><ul>'
        + ''.join(f'<li>{esc(item)}</li>' for item in items)
        + f'</ul><div class="plan-actions"><a class="btn" href="/buy/?plan={PLAN_IDS[name]}-month">在线购买</a>'
        + f'<a class="plan-alt" href="/buy/?plan={PLAN_IDS[name]}-year">按年付购买</a></div></section>'
        for n, (name, price, year, fit, badge, items) in enumerate(plans))
    billing_html = ''.join(
        f'<section class="billing-card{" billing-year" if n else ""}"><h3>{name}</h3><p class="billing-fit">{fit}</p><ul>'
        + ''.join(f'<li>{esc(item)}</li>' for item in items) + '</ul></section>'
        for n, (name, fit, items) in enumerate(BILLING))
    yes = '<span class="yes" aria-label="包含">✓</span>'
    rows = [
        ('按月付', '19 元 / 月', '29 元 / 月'),
        ('按年付（约 8 折）', '178 元 / 年', '278 元 / 年'),
        ('可激活的电脑', '2 台', '2 台'),
        ('每台电脑可登录的闲鱼账号', '1 个', '<b>不限</b>'),
        ('两台电脑一共可登录', '2 个', '<b>不限</b>'),
        ('换账号', '先退出当前账号，再扫码登录', '直接扫码添加'),
        ('Mac（Apple 芯片）与 Windows 客户端', yes, yes),
        ('自动发货：卡密、网盘链接、多规格', yes, yes),
        ('关键词自动回复', yes, yes),
        ('提醒收货、自动评价', yes, yes),
        ('经营数据与订单明细', yes, yes),
        ('设备交接', yes, yes),
        ('应用内自动更新', yes, yes),
        ('有问题直接找作者', yes, yes),
    ]
    table = ('<div class="compare-wrap"><table class="compare"><caption class="sr-only">基础版与高级版对比</caption>'
             '<thead><tr><th scope="col">权益</th><th scope="col">基础版</th><th scope="col">高级版</th></tr></thead><tbody>'
             + ''.join(f'<tr><th scope="row">{label}</th><td>{a}</td><td>{b}</td></tr>' for label, a, b in rows)
             + '</tbody></table></div>')
    faqs = [
        ('两个版本有什么区别？', '功能完全一样，区别只在每台电脑能登录几个闲鱼账号：基础版 1 个，高级版不限。只有一个店铺选基础版就够了。'),
        ('基础版怎么换账号？', '点顶部账号旁的 × 退出当前账号，再扫码登录新账号。退出后聊天记录、订单和设置都留在本机，以后重新登录同一个账号即可恢复。'),
        ('买了基础版，以后能升级吗？', '能。私聊群主把激活码升级为高级版，不用重新激活。在客户端「关于与更新」的授权信息里点「重新检查」立即生效，不点也会在 10 分钟内生效。'),
        ('按月付和按年付有什么不一样？', '软件功能一样。按年付一次付 12 个月，约 8 折：基础版 178 元一年，高级版 278 元一年。按年付还可以和作者商量定制功能，你店里需要什么具体功能，作者单独给你做，提的建议和遇到的问题也优先处理；按月付提的建议作者也会看，能做的会排进更新。'),
        ('以前买的激活码算哪个版本？', '此前购买的激活码都按高级版使用，账号数量不限，更新客户端后也不变。'),
        ('基础版激活码对客户端版本有要求吗？', '需要 1.4.0 及以上版本。官网下载的就是最新版；装着旧版本的，先在「关于与更新」里检查更新。'),
        ('没买能先下载看看吗？', '能。下载安装后不激活也能打开，看看界面和功能；想登录店铺实际用一用，进 QQ 群私聊客服可以领免费试用。正式使用要输入激活码。'),
        ('在线买了怎么拿激活码？', '在购买页用支付宝或微信付款，付款成功后页面上直接显示激活码，复制到客户端的「输入激活码」就能用。下单时留了手机号或邮箱的，关掉页面后也能在购买页的「找回订单」里查到。'),
        ('能退款吗？', REFUND_RULE),
        ('怎么续费？', '在购买页选「给已有激活码续费」，输入原来的激活码、选同一个版本付款，时长直接加到原来的码上，不用换码。付完在客户端「关于与更新」的授权信息里点「重新检查」立即生效。'),
    ]
    faq_html = ''.join(f'<details><summary>{q}</summary><p>{a}</p></details>' for q, a in faqs)
    body = head(title, desc, 'Pricing') + f'''<div class="wrap">
<div class="plans">{plan_html}</div>
<section class="content-section" aria-labelledby="billing"><div class="section-heading"><h2 id="billing">按月付还是按年付</h2><p>两种付法软件功能一样，区别在价格和能不能定制</p></div><div class="billing">{billing_html}</div></section>
<section class="content-section" aria-labelledby="compare"><div class="section-heading"><h2 id="compare">两个版本对比</h2><p>两个版本都最多激活两台电脑</p></div>{table}</section>
<section class="content-section" aria-labelledby="pricing-faq"><div class="section-heading"><h2 id="pricing-faq">关于版本和购买</h2></div><div class="faq">{faq_html}</div></section>
<div class="help-strip"><p>拿不准选哪个？进 QQ 群私聊群主，说说你有几个店铺；也可以先领免费试用。</p><a href="/#buy">加 QQ 群 →</a></div></div>'''
    pages.append(page('/pricing/', title, desc, body, '/pricing/', seo_title='闲鱼智控价格：基础版 19 元 / 月，高级版 29 元 / 月，按年付约 8 折', section='产品',
                      extra=[seo.software(ORIGIN, PLANS, LATEST, FEATURES)]))

    pages.append(buy_page())

    title = '更新日志'
    desc = '记录每个安装版的新功能、体验优化与问题修复。看看闲鱼智控最近有哪些变化。'
    releases = []
    for n, release in enumerate(RELEASES):
        groups = ''.join(f'<div class="release-group"><b>{esc(group["label"])}</b><ul>' + ''.join('<li>'+esc(item)+'</li>' for item in group['items']) + '</ul></div>' for group in release['groups'])
        releases.append(f'<article class="release" id="v{release["version"]}"><div class="release-top"><h2>v{release["version"]}</h2>' + ('<span class="tag">当前版本</span>' if n==0 else '') + f'<time datetime="{release["date"]}">{release["date"]}</time></div><h3>{esc(release["title"])}</h3><p>{esc(release["summary"])}</p>{groups}<div class="note"><p>{esc(release["upgrade"])}</p></div></article>')
    sidebar = '<aside class="doc-toc" aria-label="版本目录"><p>安装版发布记录</p>' + ''.join(f'<a href="#v{r["version"]}">v{r["version"]} · {r["date"]}</a>' for r in RELEASES) + '<a href="/download/">下载当前版本 →</a></aside>'
    body = head(title, desc, 'Product Updates') + '<div class="wrap release-layout">'+sidebar+'<div>'+''.join(releases)+'<p class="page-meta">这里记录已发布的安装版。开发中的改动将在正式发布后列出。</p></div></div>'
    pages.append(page('/changelog/',title,desc,body,'/changelog/', seo_title='闲鱼智控更新日志', modified=LATEST['date'], section='产品'))

    title = '下载客户端'
    desc = '选好你的电脑系统，下载闲鱼智控。可以先打开看看界面，登录店铺前再完成激活。'
    body = head(title,desc,'Download',f'<p class="page-meta"><span>当前版本 v{LATEST["version"]}</span><span>发布于 {LATEST["date"]}</span><a href="/changelog/">查看更新内容 →</a></p>') + '''<div class="wrap"><div class="download-platforms">
<section class="platform"><svg class="platform-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="11" rx="1.5"/><path d="M2 19h20l-2-4H4z"/></svg><h2>Mac 版</h2><p>Apple M 系列芯片<br>macOS 11 及以上 · DMG 安装包<br>暂不支持 Intel 芯片 Mac</p><a class="btn" href="https://dl.longjinapi.com/xianyu-zhikong-mac-arm64.dmg">下载 Mac 版 ↓</a><div class="platform-links"><a href="/tutorials/mac/">安装与首次使用 →</a></div></section>
<section class="platform"><svg class="platform-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M9 20h6M12 16v4"/></svg><h2>Windows 版</h2><p>64 位 Windows 10 / 11<br>EXE 安装包<br>按安装向导完成安装</p><a class="btn" href="https://dl.longjinapi.com/xianyu-zhikong-windows-x64.exe">下载 Windows 版 ↓</a><div class="platform-links"><a href="/tutorials/windows/">图文安装与激活教程 →</a></div></section></div>
<div class="note"><p>手机不能安装此客户端。请用电脑打开本页下载；如果你正在手机上浏览，可以先查看教程，再把本页链接发到电脑。</p></div>
<div class="download-info"><section><h2>第一次使用，三步开始</h2><ol><li>下载对应系统的安装包，按<a href="/tutorials/">安装教程</a>完成安装。</li><li>先打开查看界面；登录闲鱼店铺前，输入激活码完成激活。想先试用，进 QQ 群私聊客服可以领免费试用。<a href="/pricing/">看两个版本的价格 →</a></li><li>电脑保持开机联网、客户端保持运行，自动化任务才能持续工作。</li></ol></section>
<section><h2>已经安装？在客户端更新</h2><p>在客户端「关于与更新」里检查更新，按提示下载并重启安装。更新会暂时中断自动化任务，请选择合适的时间。</p><p><a href="/changelog/">查看本次更新了什么 →</a></p></section></div>
<section class="content-section" style="margin-top:48px"><h2>下载与安装常见问题</h2><div class="faq">
<details><summary>Windows 下载或安装时出现提示怎么办？</summary><p>当前 Windows 安装包没有微软代码签名。请确认下载来自本站，并结合具体提示操作。浏览器的保留步骤见<a href="/tutorials/windows/">图文教程</a>；如果系统显示「Windows 已保护你的电脑」，确认来源后可选择「更多信息」→「仍要运行」。遇到无法确认的提示，可进 QQ 群私聊客服。</p></details>
<details><summary>Mac 第一次打开怎么安装？</summary><p>打开 DMG，将「闲鱼智控」拖入「应用程序」，再从应用程序中打开。首次询问是否打开从互联网下载的 App 时确认打开。详见<a href="/tutorials/mac/">Mac 安装教程</a>。</p></details>
<details><summary>没买激活码，能先下载吗？</summary><p>能。安装后可以先打开查看界面。想登录店铺实际用一用，进 QQ 群私聊客服可以领免费试用；正式使用再购买激活码。一份授权可以激活两台电脑。</p></details>
<details><summary>官网下载慢，有其他下载入口吗？</summary><p>可到<a href="https://github.com/dev-longshun/xianyu-zhikong/releases" target="_blank" rel="noopener">GitHub Releases</a>查看镜像和校验文件。GitHub 镜像已同步当前版本，与官网下载使用同一批安装包，附有 SHA-256 校验文件。</p></details>
</div></section><div class="help-strip"><p>准备好开始配置功能了？</p><a href="/tutorials/">前往使用教程 →</a></div></div>'''
    pages.append(page('/download/',title,desc,body,'/download/', seo_title='下载闲鱼智控电脑客户端（Mac / Windows）', modified=LATEST['date'], section='产品'))
    home()
    def images(url):
        # 正文截图进图片 sitemap，方便被图片搜索收录
        main = re.search(r'<main[^>]*>(.*)</main>', (ROOT / url.lstrip('/') / 'index.html').read_text(), re.S).group(1)
        found = dict.fromkeys(re.findall(r'<img[^>]*\ssrc="(/?img/[^"]+)"', main))
        return ''.join(f'<image:image><image:loc>{ORIGIN}/{src.lstrip("/")}</image:loc></image:image>' for src in found)
    (ROOT/'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n' + ''.join(
        f'  <url><loc>{ORIGIN}{url}</loc>' + (f'<lastmod>{LASTMOD[url]}</lastmod>' if url in LASTMOD else '') + images(url) + '</url>\n' for url in pages) + '</urlset>\n')
    (ROOT/'robots.txt').write_text(seo.robots(ORIGIN))
    sections = [(name, [(u, t, d) for u, t, d, sec in PAGES if sec == name]) for name in ('产品', '安装与入门', '功能教程', '卖家经验')]
    (ROOT/'llms.txt').write_text(seo.llms_txt(ORIGIN, PLANS, LATEST, sections))
    app_guide()
    print(f'已生成 {len(pages)-1} 个内容页、sitemap.xml、robots.txt 与 app/guide.json。')


def app_guide():
    """给桌面客户端「教程」页和「联系作者」用的数据：/app/guide.json，客户端每次打开时来取。

    - 功能清单（分组、一句话说明、在软件里的位置、设置步骤）的原稿是 content/app-guide.json，只在这里维护；
      target.page / target.section 是客户端里的页面标识，客户端不认识的会自动不显示「去设置」按钮。
    - 教程列表自动带出本站全部图文、视频教程，新教程上线后客户端里跟着出现。
    - 联系方式暂不下发（官网已改 QQ 群，客户端弹框还只认微信），客户端里显示「到官网查看联系方式」。
    字段含义改动要同步软件本体 desktop/src/lib/siteGuide.ts；只加字段不用升 schema。
    """
    source = json.loads((ROOT / 'content/app-guide.json').read_text())
    tutorials = [
        {'slug': 'windows', 'kind': 'install', 'title': 'Windows 安装与激活', 'desc': '从浏览器下载到安装向导，再到输入激活码。'},
        {'slug': 'mac', 'kind': 'install', 'title': 'Mac 安装与首次使用', 'desc': '下载 DMG、拖入应用程序，完成激活后开始使用。'},
    ]
    tutorials += [{'slug': g['slug'], 'kind': 'guide', 'title': g['title'], 'desc': g.get('card_text') or g['desc']} for g in GUIDES]
    guide_slugs = {g['slug'] for g in GUIDES}
    tutorials += [{'slug': v['slug'], 'kind': 'video', 'title': v.get('card_title') or v['title'], 'desc': v.get('card_text') or v['desc']}
                  for v in VIDEOS if v['slug'] not in guide_slugs]
    for item in tutorials:
        item['url'] = f"{ORIGIN}/tutorials/{item['slug']}/"
    known = {item['slug'] for item in tutorials}
    for group in source['groups']:
        for feature in group['features']:
            slug = feature.get('tutorial')
            if slug and slug not in known:
                raise SystemExit(f"content/app-guide.json：功能「{feature['title']}」指向的教程 {slug} 不存在")

    # 2026-11-25 起官网联系方式改成 QQ 群。客户端「联系作者」弹框的文案写死了「微信号」「用微信扫一扫」，
    # 直接塞群号会显示成微信号，所以先不下发联系方式：客户端显示「到官网查看联系方式」并打开官网购买卡。
    # 软件本体改成支持 QQ 群后，再在这里按 tools/contact-block.html 下发群号和二维码。
    contact = {'visible': False, 'buyUrl': ORIGIN + '/#buy'}
    data = {'schema': 1, 'tutorialsUrl': ORIGIN + '/tutorials/', 'start': source['start'], 'groups': source['groups'],
            'tutorials': tutorials, 'contact': contact}
    target = ROOT / 'app/guide.json'
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def buy_page():
    """官网在线购买（2026-12-08）：页面骨架在这里，下单、付款、取码由 /buy.js 调激活码登记处的 /api/v1/shop/*。

    价格以登记处为准（接口 /api/v1/shop/plans）；这里的 PLANS 只用来在接口回来之前先画出四个商品。
    登记处没开放在线购买、或者连不上时，页面改成引导进 QQ 群购买。
    样式沿用价格页：全站宋体、象牙白卡片、胶囊按钮；左边选商品，右边订单（手机上叠成一列）。"""
    title = '购买激活码'
    desc = '用支付宝或微信在线付款，付完立刻拿到激活码。一份授权可以激活两台电脑，Mac 和 Windows 都能用；也可以给已有的激活码续费。'
    tiles = ''.join(
        f'<label class="buy-plan" data-plan="{PLAN_IDS[name]}-{period}" data-tier="{PLAN_IDS[name]}">'
        f'<input type="radio" name="plan" value="{PLAN_IDS[name]}-{period}">'
        f'<span class="buy-plan-top"><span class="buy-plan-name">{name}</span><span class="buy-plan-period">{label}</span></span>'
        f'<span class="buy-plan-price"><b>{price}</b> 元 / {unit}</span>'
        f'<span class="buy-plan-fit">{fit}{"，约 8 折" if period == "year" else ""}</span></label>'
        for name, month, year, fit, badge, items in PLANS
        for period, label, price, unit in (('month', '按月付', month, '月'), ('year', '按年付', year, '年')))
    body = head(title, desc, 'Buy') + f'''<div class="wrap buy-page" id="buy-app">
<noscript><p class="note">在线购买需要开启 JavaScript。也可以<a class="text-link" href="/#buy">进 QQ 群私聊群主购买</a>。</p></noscript>
<p class="buy-banner" id="buy-last" hidden></p>
<div class="buy-closed note" id="buy-closed" hidden><p id="buy-closed-text">在线购买暂未开放。</p><p><a class="text-link" href="/#buy">进 QQ 群私聊群主购买 →</a></p></div>

<form class="buy-form" id="buy-form" novalidate>
<div class="buy-main">
<div class="buy-trial"><p>还没用过？先进 QQ 群找客服领一天高级版试用，确认合用再买。</p><a href="/#buy">加 QQ 群 →</a></div>
<div class="buy-kind" role="radiogroup" aria-label="买新码还是续费"><label><input type="radio" name="kind" value="new" checked>买新激活码</label><label><input type="radio" name="kind" value="renew">给已有激活码续费</label></div>
<div class="buy-renew" id="buy-renew" hidden><div class="buy-inline"><input id="buy-renew-code" type="text" inputmode="latin" autocomplete="off" spellcheck="false" placeholder="原来的激活码，比如 ABCD-EFGH-JKMN-PQRS" aria-label="原来的激活码"><button type="button" class="btn btn-ghost" id="buy-renew-check">查一下</button></div><p class="buy-hint" id="buy-renew-info">续费只能选同一个版本，时长加在原来的码上，不用换码。</p></div>
<div class="buy-plans" id="buy-plans" role="radiogroup" aria-label="版本和时长">{tiles}</div>
<p class="buy-hint">两个版本功能完全一样，区别只在每台电脑能登录几个闲鱼账号。<a class="text-link" href="/pricing/">看两个版本的详细对比</a></p>
</div>

<aside class="buy-order" aria-label="订单">
<h2>订单</h2>
<p class="buy-order-item" id="buy-order-item">先在左边选一个版本和时长</p>
<p class="buy-order-total">合计 <b id="buy-total">0</b> 元</p>
<label class="buy-field" for="buy-contact">联系方式<span>选填</span></label>
<input id="buy-contact" type="text" maxlength="64" autocomplete="email" placeholder="手机号或邮箱">
<p class="buy-hint">关掉页面、换了设备后，凭订单号和它找回激活码。</p>
<p class="buy-field">付款方式</p>
<div class="buy-channels" id="buy-channels" role="radiogroup" aria-label="付款方式"></div>
<div class="buy-captcha" id="buy-captcha" hidden><div id="buy-captcha-widget"></div><p class="buy-error" id="buy-captcha-msg" role="alert"></p></div>
<button type="submit" class="btn buy-pay-btn" id="buy-submit">去付款</button>
<p class="buy-error" id="buy-error" role="alert"></p>
<p class="buy-refund-note">付款前请看：只有激活失败才退款，其他情况不退，也不支持无理由退款。拿不准合不合用，先领一天试用。</p>
<ul class="buy-notes"><li>付完立刻显示激活码</li><li>一份授权激活两台电脑</li><li>从第一次激活开始计时</li></ul>
</aside>
</form>

<section class="buy-panel" id="buy-pay" hidden aria-live="polite">
<h2 id="buy-pay-title">扫码付款</h2><p class="buy-pay-meta" id="buy-pay-meta"></p>
<div class="buy-qr" id="buy-qr"></div><p class="buy-pay-hint" id="buy-pay-hint"></p>
<p class="buy-pay-status" id="buy-pay-status">等待付款…</p>
<p class="buy-pay-actions"><a class="btn" id="buy-pay-open" href="#" hidden>打开支付宝付款</a><button type="button" class="btn btn-ghost" id="buy-pay-back">换个商品或付款方式</button></p>
</section>

<section class="buy-panel buy-result" id="buy-result" hidden aria-live="polite">
<h2 id="buy-result-title">付款成功</h2><p id="buy-result-lede"></p>
<div class="buy-code" id="buy-code-box"><code id="buy-code"></code><button type="button" class="btn btn-sm" id="buy-copy">复制激活码</button></div>
<p class="buy-pay-meta" id="buy-result-meta"></p>
<ol class="buy-steps" id="buy-result-steps"><li>还没装客户端的，先<a class="text-link" href="/download/">下载安装</a>。</li><li>打开客户端，点「输入激活码」，粘贴上面的激活码完成激活。</li><li>一份授权可以激活两台电脑；遇到问题<a class="text-link" href="/#buy">进 QQ 群</a>私聊群主。</li></ol>
<p><button type="button" class="btn btn-ghost" id="buy-again">再买一份</button></p>
</section>

<div class="faq buy-lookup"><details id="buy-lookup"><summary>找回订单</summary>
<form class="buy-inline" id="buy-lookup-form" novalidate><input id="buy-lookup-no" type="text" autocomplete="off" spellcheck="false" placeholder="订单号，XZ 开头" aria-label="订单号"><input id="buy-lookup-contact" type="text" autocomplete="email" placeholder="下单时留的手机号或邮箱" aria-label="联系方式"><button type="submit" class="btn btn-ghost">查订单</button></form>
<p>下单时没留联系方式、又关掉了页面的，带上订单号进 QQ 群私聊群主。</p></details>
<details id="buy-refund"><summary>退款规则</summary><p>{REFUND_RULE}</p></details></div>
</div>
<script src="/vendor/qrcode-1.4.4.js" defer></script><script src="{ASSET['buy.js']}" defer></script>'''
    return page('/buy/', title, desc, body, '/buy/', seo_title='在线购买闲鱼智控激活码（支付宝 / 微信）', section='产品')


def home():
    """首页是手写的：只重写 seo 标记之间的 head 片段（canonical、分享卡片、结构化数据），再生成 index.md。"""
    path = ROOT / 'index.html'
    source = path.read_text()
    faqs = seo.faqs_in(source)
    schemas = [
        {'@context': 'https://schema.org', **seo.organization(ORIGIN)},
        {'@context': 'https://schema.org', '@type': 'WebSite', '@id': ORIGIN + '/#site', 'name': '闲鱼智控', 'url': ORIGIN + '/',
         'inLanguage': 'zh-CN', 'publisher': {'@id': ORIGIN + '/#org'}},
        seo.software(ORIGIN, PLANS, LATEST, FEATURES),
    ] + ([seo.faq_schema(faqs)] if faqs else [])
    title = re.search(r'<title>(.*?)</title>', source).group(1)
    desc = re.search(r'<meta name="description" content="([^"]*)"', source).group(1)
    block = ('<!-- seo:start 由 tools/build_pages.py 生成，改这里会被覆盖 -->\n'
             f'<link rel="canonical" href="{ORIGIN}/">\n<meta name="author" content="闲鱼智控">\n'
             '<meta name="keywords" content="闲鱼自动发货,闲鱼自动发货软件,闲鱼自动回复,闲鱼卡密自动发货,闲鱼虚拟商品自动发货,闲鱼多店铺管理">\n'
             f'<meta property="og:type" content="website"><meta property="og:site_name" content="闲鱼智控"><meta property="og:title" content="{title}">'
             f'<meta property="og:description" content="{desc}"><meta property="og:url" content="{ORIGIN}/"><meta property="og:image" content="{ORIGIN}/img/t-msg.webp">\n'
             '<link rel="alternate" type="text/markdown" href="/index.md">\n'
             + seo.ld(schemas) + '\n<!-- seo:end -->')
    source, n = re.subn(r'<!-- seo:start.*?<!-- seo:end -->', lambda _m: block, source, flags=re.S)
    if n != 1:
        raise SystemExit('index.html 里没找到 <!-- seo:start --> … <!-- seo:end --> 标记')
    # 首页手写的 css / js 引用也换成带指纹的地址（见 ASSET）
    source = re.sub(r'(href|src)="/?(style\.css|site\.css|site\.js|main\.js)(?:\?v=[0-9a-f]+)?"',
                    lambda m: f'{m.group(1)}="{ASSET[m.group(2)]}"', source)
    path.write_text(source)
    (ROOT / 'index.md').write_text(seo.markdown_page(source, ORIGIN, '/'))
    PAGES.insert(0, ('/', '闲鱼智控首页：功能、价格、下载', desc, '产品'))


if __name__ == '__main__':
    build()
