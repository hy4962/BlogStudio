#!/usr/bin/env python3
"""Minimal, opt-in FNOS blog bridge. Python 3.10+, Git, trusted local repo."""
import os, sys, json, hashlib, secrets, hmac, subprocess, threading, time, base64, re, tempfile
from pathlib import Path
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, unquote, quote

REPO = Path(os.environ["BLOG_REPO"]).resolve(strict=True)
ROOT = (REPO / os.environ.get("BLOG_CONTENT_ROOT", "posts")).resolve(strict=True)
ROOT.relative_to(REPO)
ORIGIN = os.environ["BLOG_SITE_ORIGIN"].rstrip("/")
PASSWORD_FILE = Path(os.environ["BLOG_ADMIN_PASSWORD_FILE"])
WEB_ROOT = Path(os.environ.get("BLOG_WEB_ROOT","/app/web")).resolve(strict=True)
PASSWORD_MIN=8
PASSWORD_MAX=256
PASSWORD_TAG="$blogstudio-pbkdf2-sha256-v1$"
PASSWORD_ROUNDS=600000
def valid_password(value):
    return isinstance(value,str) and PASSWORD_MIN<=len(value)<=PASSWORD_MAX and value==value.strip() and not any(ord(c)<32 or ord(c)==127 for c in value)
def load_password_record():
    if PASSWORD_FILE.is_symlink():raise SystemExit("Password file must not be a symbolic link.")
    raw=PASSWORD_FILE.read_text(encoding="utf-8").strip()
    if raw.startswith(PASSWORD_TAG):
        parts=raw[len(PASSWORD_TAG):].split("$")
        if len(parts)!=2 or not re.fullmatch(r"[0-9a-f]{32}",parts[0]) or not re.fullmatch(r"[0-9a-f]{64}",parts[1]):
            raise SystemExit("Invalid administrator password verifier. Reset securely via FNOS.")
        return ("pbkdf2",bytes.fromhex(parts[0]),bytes.fromhex(parts[1]))
    if not valid_password(raw):raise SystemExit("Administrator password must contain 8 to 256 characters.")
    return ("legacy",raw.encode("utf-8"))
def password_matches(value,record):
    if not valid_password(value):return False
    if record[0]=="legacy":return hmac.compare_digest(record[1],value.encode("utf-8"))
    actual=hashlib.pbkdf2_hmac("sha256",value.encode("utf-8"),record[1],PASSWORD_ROUNDS)
    return hmac.compare_digest(actual,record[2])
def persist_password(value):
    if not valid_password(value):raise ValueError("密码必须为 8–256 个字符，且首尾无空白")
    if PASSWORD_FILE.is_symlink():raise ValueError("密码文件不允许为符号链接")
    salt=secrets.token_bytes(16)
    hashed=hashlib.pbkdf2_hmac("sha256",value.encode("utf-8"),salt,PASSWORD_ROUNDS)
    record=(PASSWORD_TAG+salt.hex()+"$"+hashed.hex()+"\n").encode("utf-8")
    fd,tmp=tempfile.mkstemp(prefix=".blogstudio-password-",dir=PASSWORD_FILE.parent)
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,"wb") as f:f.write(record);f.flush();os.fsync(f.fileno())
        os.replace(tmp,PASSWORD_FILE)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return ("pbkdf2",salt,hashed)
origin_url=urlsplit(ORIGIN)
if origin_url.scheme!="https" or not origin_url.hostname or origin_url.username or origin_url.password or origin_url.path or origin_url.query or origin_url.fragment:
    raise SystemExit("Require exact HTTPS origin (e.g. https://admin.example.com).")
PASSWORD_RECORD=load_password_record()
if PASSWORD_RECORD[0]=="legacy":
    PASSWORD_RECORD=persist_password(PASSWORD_RECORD[1].decode("utf-8"))
TMP = Path(os.environ.get("BLOG_BRIDGE_TEMP", str(Path.home() / ".blog-bridge-temp"))).resolve()
if TMP == REPO or REPO in TMP.parents or TMP in REPO.parents:
    raise SystemExit("BLOG_BRIDGE_TEMP must be isolated outside the repository.")
TMP.mkdir(mode=0o700, parents=True, exist_ok=True)
os.chmod(TMP, 0o700)
MDS={".md",".markdown",".mdx"}
IMGS={".png": "image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp",".gif":"image/gif",".avif":"image/avif"}
MAX_MD=2*1024*1024; MAX_IMG=8*1024*1024; MAX_BODY=13*1024*1024
LOCK=threading.RLock(); tickets={}
def fail(msg): raise ValueError(msg)
def git(*args, allow=False, raw=False):
    env=dict(os.environ,GIT_TERMINAL_PROMPT="0",GIT_OPTIONAL_LOCKS="0",LC_ALL="C.UTF-8")
    p=subprocess.run(["git","-C",str(REPO),"-c","core.quotepath=false","-c","core.hooksPath=/dev/null","-c","diff.external=",*args],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    if p.returncode!=0:
        if allow: return None
        # Do not return raw remote credentials or arbitrary Git diagnostics.
        msg=p.stderr.decode("utf-8","replace").strip().splitlines()
        safe=re.sub(r'https?://[^\s]+','[remote URL]',msg[-1] if msg else "Git command failed")
        fail("Git 操作失败: "+safe[:350])
    return p.stdout if raw else p.stdout.decode("utf-8","replace")
if git("rev-parse","--show-toplevel").strip()!=str(REPO): raise SystemExit("BLOG_REPO must be the Git repository root.")
def safe_path(name, types=None, existing=False):
    if not isinstance(name,str) or len(name)>1200 or not name or "\x00" in name or "\\" in name or name.startswith("/") or any(p in ("",".","..",".git") for p in name.split("/")):
        fail("非法仓库路径")
    candidate=REPO/name
    # Resolve every ancestor and disallow symbolic links, including the leaf.
    cur=REPO
    for part in Path(name).parts:
        cur=cur/part
        if cur.is_symlink(): fail("禁止符号链接")
    real=candidate.resolve(strict=existing)
    if real!=ROOT and ROOT not in real.parents: fail("路径不在允许的内容目录")
    if real==ROOT or real.exists() and not real.is_file(): fail("只允许普通文件")
    if types is not None and real.suffix.lower() not in types: fail("文件类型不在允许范围")
    if not real.parent.is_dir(): fail("父目录不存在")
    return real
def rpath(p):return p.relative_to(REPO).as_posix()
def read_bytes(p,limit):
    if p.stat().st_size>limit:fail("文件超出大小限制")
    return p.read_bytes()
def digest(data):return hashlib.sha256(data).hexdigest()
def current_hash(p):
    return digest(read_bytes(p,MAX_IMG)) if p.exists() else "absent"
def head():return git("rev-parse","HEAD").strip()
def tracked(name):
    return git("ls-files","--error-unmatch","--",name,allow=True) is not None
def front(text):
    lines=text.splitlines(); result={}
    if lines and lines[0].strip()=="---":
        for l in lines[1:]:
            if l.strip()=="---":break
            m=re.match(r"^([A-Za-z][\w-]*):\s*(.*)$",l)
            if m:result[m[1]]=m[2].strip().strip("'\"")
    return result
def local_cover(p, metadata):
    # Images are resolved exclusively from the validated article's relative frontmatter.
    # Never accept remote URLs, absolute paths, traversal, SVG, or symlinks.
    ref=metadata.get("image","")
    if not ref or len(ref)>1000:return None
    try:
        u=urlsplit(ref)
        if u.scheme or u.netloc or u.query or u.fragment:return None
        decoded=unquote(u.path)
        relative=Path(decoded)
        if not decoded or relative.is_absolute() or ".." in relative.parts or "\\" in decoded:return None
        image=safe_path(rpath(p.parent/relative),set(IMGS),True)
        if not image.is_file() or not 0<image.stat().st_size<=MAX_IMG:return None
        return image
    except (ValueError,OSError):return None

def cover_content(name):
    p=safe_path(name,MDS,True)
    image=local_cover(p,front(read_bytes(p,MAX_MD).decode("utf-8")))
    if image is None:return None
    return read_bytes(image,MAX_IMG),IMGS[image.suffix.lower()]

NEW_CATEGORIES={"Windows":"Windows","ai":"AI","anime":"动漫","blog":"博客","deploy":"部署","life":"生活","network":"网络","recommend":"推荐"}
def create_categories():
    result=[]
    for p in sorted(ROOT.iterdir()):
        key=p.name
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}",key) and p.is_dir() and not p.is_symlink() and p.resolve()==p:
            result.append({"directory":key,"label":NEW_CATEGORIES.get(key,key)})
    return result
def get_status():
    raw=git("status","--porcelain=v1","-z","--untracked-files=all","--no-renames",raw=True)
    changes=[]
    for line in raw.decode("utf-8","replace").split("\x00"):
        if len(line)<4:continue
        code=line[:2]; name=line[3:]
        try:safe_path(name,MDS|set(IMGS));allowed=True
        except (ValueError,OSError):allowed=False
        changes.append({"path":name,"status":code.strip(),"kind":"文章" if Path(name).suffix.lower() in MDS else "资源","allowed":allowed})
    branch=git("branch","--show-current").strip()
    upstream=(git("rev-parse","--abbrev-ref","--symbolic-full-name","@{upstream}",allow=True) or "").strip()
    ahead=behind=None
    if upstream:
        result=git("rev-list","--left-right","--count","HEAD...@{upstream}",allow=True)
        if result: ahead,behind=map(int,result.split())
    articles=[]
    # Git tracked + nonignored untracked files; no arbitrary filesystem walk.
    listing=git("ls-files","-z","--cached","--others","--exclude-standard",raw=True)
    for name in sorted(set(listing.decode("utf-8","replace").split("\x00"))):
        if not name or Path(name).suffix.lower() not in MDS:continue
        try:
            p=safe_path(name,MDS,True); content=read_bytes(p,MAX_MD).decode("utf-8"); m=front(content)
            cover=local_cover(p,m)
            cover_url="/api/cover?path="+quote(name,safe="") if cover else ""
            articles.append({"path":name,"title":m.get("title") or p.stem,"date":m.get("published",m.get("date",""))[:40],"category":m.get("category","")[:80],"coverUrl":cover_url})
        except (ValueError,OSError,UnicodeError):continue
        if len(articles)>=3000:break
    articles.sort(key=lambda a:(a["date"],a["path"]),reverse=True)
    logs=[]
    for row in (git("log","-12","--format=%h%x09%cs%x09%s",allow=True) or "").splitlines():
        cells=row.split("\t",2)
        if len(cells)==3:logs.append({"hash":cells[0],"date":cells[1],"message":cells[2]})
    full=head()
    return {"repo":str(REPO),"branch":branch or "(detached HEAD)","head":full[:12],"headFull":full,"upstream":upstream,"ahead":ahead,"behind":behind,"changes":changes,"articles":articles,"createCategories":create_categories(),"logs":logs,"temp":len(temp_files()),"sync":sync_state()}
def temp_files():
    return [p for p in TMP.iterdir() if p.name.startswith("blogbridge-") and p.is_file() and not p.is_symlink()]
def article(name):
    p=safe_path(name,MDS,True); raw=read_bytes(p,MAX_MD);text=raw.decode("utf-8")
    baseline=git("show","HEAD:"+name,allow=True,raw=True) or b""
    if len(baseline)>MAX_MD:fail("原始文章过大")
    img=front(text).get("image","");cover_path="";cover_data=""
    if img and not img.startswith(("/","http:","https:","data:")):
        possible=(p.parent/unquote(img)).resolve()
        try:
            cover_path=rpath(possible); image=safe_path(cover_path,set(IMGS))
            if image.exists():cover_data="data:"+IMGS[image.suffix.lower()]+";base64,"+base64.b64encode(read_bytes(image,MAX_IMG)).decode()
        except (ValueError,OSError):cover_path=""
    if not cover_path: cover_path=rpath(p.parent/"cover.webp")
    return {"text":text,"base":baseline.decode("utf-8","replace"),"hash":digest(raw),"coverPath":cover_path,"coverData":cover_data}
def diff(name):
    safe_path(name,MDS|set(IMGS))
    output=git("diff","--no-ext-diff","--no-textconv","HEAD","--",name,allow=True) or ""
    if not output and not tracked(name):
        p=safe_path(name,MDS|set(IMGS),True)
        if p.suffix.lower() in MDS: output="未跟踪文件\n"+"\n".join("+"+l for l in read_bytes(p,MAX_MD).decode("utf-8").splitlines())
        else:output="未跟踪的二进制文件"
    return output[:MAX_MD]
def decode_cover(data,suffix):
    if not isinstance(data,str) or not data.startswith("data:"+IMGS[suffix]+";base64,"):fail("图片类型及扩展名不一致")
    try:raw=base64.b64decode(data.split(",",1)[1],validate=True)
    except Exception:fail("图片编码无效")
    if len(raw)>MAX_IMG or not raw:fail("封面大小无效")
    typ=IMGS[suffix]
    valid=(typ=="image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n") or typ=="image/jpeg" and raw.startswith(b"\xff\xd8\xff") or typ=="image/webp" and raw.startswith(b"RIFF") and raw[8:12]==b"WEBP" or typ=="image/gif" and raw[:6] in (b"GIF87a",b"GIF89a") or typ=="image/avif" and raw[4:8]==b"ftyp" and b"avif" in raw[:40])
    if not valid:fail("图片文件签名不匹配")
    return raw
def cover_bytes(c):
    if not isinstance(c,dict):fail("封面数据格式错误")
    p=safe_path(c.get("path"),set(IMGS))
    return p,decode_cover(c.get("data"),p.suffix.lower())

def one_line(value,name,limit,required=False):
    if not isinstance(value,str) or len(value)>limit or any(ord(ch)<32 or ord(ch)==127 for ch in value):
        fail(name+"格式或长度无效")
    value=value.strip()
    if required and not value:fail("请填写"+name)
    try:value.encode("utf-8")
    except UnicodeError:fail(name+"含无效字符")
    return value

def new_article_plan(payload):
    if not isinstance(payload,dict):fail("无效的新建文章载荷")
    category=payload.get("category");slug=payload.get("slug")
    if not isinstance(category,str) or category not in {x["directory"] for x in create_categories()}:fail("请选择现有文章分类目录")
    if not isinstance(slug,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}",slug):fail("文章目录名须为 1–80 个英文字母、数字、连字符或下划线，首字符为字母或数字")
    parent=ROOT/category
    dest=parent/slug
    if any(x.name.casefold()==slug.casefold() for x in parent.iterdir()):fail("文章目录已经存在，请更换目录名")
    # Refuse reuse of tracked/deleted paths as well, including casing conflicts on Windows.
    prefix=rpath(dest).casefold()+"/"
    for listing in (git("ls-files","-z","--",rpath(parent),raw=True),git("ls-tree","-r","-z","--name-only","HEAD","--",rpath(parent),raw=True)):
        for former in listing.decode("utf-8","replace").split("\x00"):
            if former.casefold()==prefix[:-1] or former.casefold().startswith(prefix):fail("目录已有 Git 跟踪记录，请选择新目录名或编辑旧文章")
    title=one_line(payload.get("title"),"标题",200,True)
    published=payload.get("published")
    if not isinstance(published,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",published):fail("发布日期须为 YYYY-MM-DD")
    try:date.fromisoformat(published)
    except ValueError:fail("发布日期无效")
    description=one_line(payload.get("description",""),"简介",1000)
    tags=payload.get("tags",[])
    if not isinstance(tags,list) or len(tags)>20:fail("标签最多 20 个")
    tags=list(dict.fromkeys(one_line(x,"标签",80,True) for x in tags))
    draft=payload.get("draft")
    if type(draft) is not bool:fail("请选择草稿或正式文章")
    body=payload.get("body")
    if not isinstance(body,str):fail("正文格式无效")
    if re.match(r"^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)",body):fail("正文请勿重复包含 YAML frontmatter；请将标题、日期、标签等填写在上方")
    cover=payload.get("cover")
    cover_name="";cover_raw=None
    if cover is not None:
        if not isinstance(cover,dict) or not isinstance(cover.get("data"),str):fail("封面数据格式无效")
        data=cover["data"]
        m=re.match(r"^data:(image/(?:png|jpeg|webp|gif|avif));base64,",data)
        if not m:fail("封面仅支持 PNG、JPEG、WebP、GIF、AVIF")
        ext={"image/png":".png","image/jpeg":".jpg","image/webp":".webp","image/gif":".gif","image/avif":".avif"}[m[1]]
        cover_name="cover"+ext;cover_raw=decode_cover(data,ext)
    q=lambda x:json.dumps(x,ensure_ascii=False)
    frontmatter="---\ntitle: "+q(title)+"\npublished: "+published+"\ndescription: "+q(description)+"\ntags: "+q(tags)+"\ncategory: "+q(NEW_CATEGORIES.get(category,category))+"\nimage: "+q("./"+cover_name if cover_name else "")+"\ndraft: "+str(draft).lower()+"\n---\n\n"
    try:raw=(frontmatter+body+( "" if body.endswith("\n") else "\n")).encode("utf-8")
    except UnicodeError:fail("正文含无效字符")
    if len(raw)>MAX_MD:fail("完整 Markdown 不能超过 2 MiB")
    return dest,raw,cover_name,cover_raw

def create_article_files(payload):
    dest,raw,cover_name,cover_raw=new_article_plan(payload)
    # Exclusive mkdir + exclusive file open. Never overwrite an existing directory or file.
    dest.mkdir(mode=0o755,exist_ok=False)
    created=[]
    dfd=None
    try:
        dfd=os.open(dest,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        def write_new(name,content):
            fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644,dir_fd=dfd)
            created.append((name,os.fstat(fd).st_ino))
            with os.fdopen(fd,"wb") as f:f.write(content);f.flush();os.fsync(f.fileno())
        if cover_name:write_new(cover_name,cover_raw)
        write_new("index.md",raw)
    except Exception:
        # Delete only files created by this operation (check inode); preserve any concurrent unrelated files.
        if dfd is not None:
            for name,ino in reversed(created):
                try:
                    if os.stat(name,dir_fd=dfd,follow_symlinks=False).st_ino==ino:os.unlink(name,dir_fd=dfd)
                except OSError:pass
            try:
                if dest.stat(follow_symlinks=False).st_ino==os.fstat(dfd).st_ino:dest.rmdir()
            except OSError:pass
        else:
            try:dest.rmdir()
            except OSError:pass
        raise
    finally:
        if dfd is not None:os.close(dfd)
    return "新文章已保存到 "+rpath(dest/"index.md")+"（未提交、未推送）"

def scope_paths(payload):
    paths=payload.get("paths")
    if not isinstance(paths,list) or not paths or len(paths)>300:fail("请选择 1–300 个文件")
    if len(set(paths))!=len(paths):fail("重复文件")
    status={x["path"]:x for x in get_status()["changes"]}
    for p in paths:
        safe_path(p,MDS|set(IMGS))
        if p not in status or not status[p]["allowed"]:fail("文件不在允许的未提交变更范围")
        if "U" in status[p]["status"] or status[p]["status"] in ("AA","DD"):fail("请先通过 Git 解决冲突")
    return paths
def snapshot(action,payload):
    if not isinstance(payload,dict):fail("无效载荷")
    marker={"head":head()}
    if action=="create":
        dest,raw,cover_name,cover_raw=new_article_plan(payload)
        parent=dest.parent.stat()
        marker["newPath"]=rpath(dest/"index.md")
        marker["parent"]=[parent.st_dev,parent.st_ino]
    elif action=="save":
        p=safe_path(payload.get("path"),MDS,True)
        txt=payload.get("text")
        if not isinstance(txt,str) or len(txt.encode())>MAX_MD:fail("Markdown 文件过大或无效")
        if current_hash(p)!=payload.get("hash"):fail("文件已被其他进程修改，请重新读取后编辑")
        marker["files"]={rpath(p):current_hash(p)}
        if payload.get("cover"):
            img,_=cover_bytes(payload["cover"])
            if p.parent not in img.parents:fail("封面必须在文章目录内")
            marker["files"][rpath(img)]=current_hash(img)
    elif action in ("discard","commit"):
        paths=scope_paths(payload)
        marker["files"]={p:current_hash(safe_path(p,MDS|set(IMGS))) for p in paths}
        marker["status"]=digest(git("status","--porcelain=v1","-z","--untracked-files=all","--no-renames",raw=True))
        if action=="commit":
            msg=payload.get("message")
            if not isinstance(msg,str) or not msg.strip() or len(msg)>500:fail("提交信息长度无效")
    elif action=="push":
        s=get_status()
        if s["headFull"]!=payload.get("head") or not s["upstream"] or s["ahead"] is None or s["ahead"]<=0 or s["behind"]!=0:fail("当前分支未配置上游、无待推送提交、落后或 HEAD 已改变")
        marker["upstream"]=s["upstream"];marker["upstreamHead"]=git("rev-parse","@{upstream}").strip()
    elif action=="pull":
        if payload.get("head")!=head():fail("HEAD 已变化，请刷新仓库状态")
        if not workspace_clean():fail("请先处理未提交更改再拉取")
        marker["tracking"]=tracking()
        marker["status"]=digest(git("status","--porcelain=v1","-z","--untracked-files=all",raw=True))
    elif action=="schedule":
        if type(payload.get("enabled")) is not bool or type(payload.get("minutes")) is not int or payload["minutes"] not in SYNC_INTERVALS:fail("自动同步间隔无效")
        state=sync_state()
        marker["schedule"]=[state["enabled"],state["minutes"],state["nextRun"]]
    elif action=="cleanup":
        marker["temp"]=[(p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in sorted(temp_files())]
    else:fail("未知操作")
    return marker
def atomic(p,raw):
    # Atomic same-directory replacement; no symlink targets.
    if p.is_symlink():fail("文件已变为符号链接")
    mode=(p.stat().st_mode & 0o777) if p.exists() else 0o644
    fd,tmp=tempfile.mkstemp(prefix=".blogbridge-",dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.chmod(tmp,mode);os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def operation(action,p):
    if action=="create":return create_article_files(p)
    if action=="save":
        md=safe_path(p["path"],MDS,True)
        if p.get("cover"):
            image,raw=cover_bytes(p["cover"]);atomic(image,raw)
        atomic(md,p["text"].encode("utf-8"));return "已写入 Markdown/封面，未提交"
    if action=="discard":
        paths=p["paths"]
        # HEAD-tracked files restored; selected non-HEAD files removed from index and worktree only.
        known=[];new=[]
        for name in paths:
            if git("cat-file","-e","HEAD:"+name,allow=True) is not None:known.append(name)
            else:new.append(name)
        if known:git("restore","--source=HEAD","--staged","--worktree","--",*known)
        for name in new:
            item=safe_path(name,MDS|set(IMGS))
            if tracked(name):git("rm","--cached","-f","--",name)
            if item.exists():item.unlink()
        return "已撤销选中变更："+str(len(paths))+" 个文件"
    if action=="commit":
        paths=p["paths"]
        # Stage only the explicitly chosen paths and commit only those paths.
        git("add","-A","--",*paths)
        git("commit","--only","-m",p["message"],"--",*paths)
        return "本地提交成功："+head()[:12]
    if action=="push":
        branch=git("branch","--show-current").strip()
        remote=(git("config","--get","branch."+branch+".remote",allow=True) or "").strip()
        merge=(git("config","--get","branch."+branch+".merge",allow=True) or "").strip()
        if not remote or remote=="." or remote.startswith("-") or not merge.startswith("refs/heads/"):fail("不支持当前上游配置")
        git("push","--",remote,"HEAD:"+merge)
        return "Git 推送成功；请检查部署平台构建状态"
    if action=="pull":return pull_latest("manual")
    if action=="schedule":return configure_sync(p)
    if action=="cleanup":
        files=temp_files()
        for item in files:item.unlink()
        return "已清理桥接器临时文件："+str(len(files))+" 个"
# Repository-local control state stays outside the tracked article files.
SYNC_FILE=REPO/".git"/"blogstudio-sync.json"
SYNC_INTERVALS={5,15,30,60,120,360,720,1440}
def sync_state():
    state={"enabled":False,"minutes":60,"nextRun":None,"lastRun":None,"lastResult":None,"history":[]}
    try:
        data=json.loads(SYNC_FILE.read_text(encoding="utf-8"))
        if type(data.get("enabled")) is not bool or type(data.get("minutes")) is not int or data["minutes"] not in SYNC_INTERVALS:
            return state
        state.update({"enabled":data["enabled"],"minutes":data["minutes"],"nextRun":data.get("nextRun") if isinstance(data.get("nextRun"),(int,float)) else None,"lastRun":data.get("lastRun"),"lastResult":data.get("lastResult"),"history":data.get("history",[])[:12] if isinstance(data.get("history"),list) else []})
        if not state["enabled"]:state["nextRun"]=None
        elif state["nextRun"] is None:
            # Persisted enabled state must have a deadline; corrupt/incomplete config fails closed.
            state["enabled"]=False
    except (OSError,ValueError,TypeError):pass
    return state
def write_sync(state):
    atomic(SYNC_FILE,json.dumps(state,ensure_ascii=False,indent=2).encode("utf-8"))
    os.chmod(SYNC_FILE,0o600)
def sync_log(status,message,trigger):
    s=sync_state();entry={"at":int(time.time()),"status":status,"message":message,"trigger":trigger}
    s["lastRun"]=entry["at"];s["lastResult"]=entry;s["history"]=[entry]+s["history"][:11]
    write_sync(s)
def workspace_clean():
    return not git("status","--porcelain=v1","-z","--untracked-files=all",raw=True)
def tracking():
    branch=git("branch","--show-current").strip()
    if not branch:fail("当前为 detached HEAD，无法同步")
    remote=(git("config","--get","branch."+branch+".remote",allow=True) or "").strip()
    upstream=(git("rev-parse","--abbrev-ref","--symbolic-full-name","@{upstream}",allow=True) or "").strip()
    merge=(git("config","--get","branch."+branch+".merge",allow=True) or "").strip()
    if not remote or remote=="." or remote.startswith("-") or not upstream or not merge.startswith("refs/heads/"):
        fail("当前分支未配置有效上游，无法同步")
    return branch,remote,upstream,merge
def pull_latest(trigger):
    # Scheduler and user operations share LOCK. Never stash, reset, rebase, force, or merge a divergent branch.
    try:
        if not workspace_clean():
            msg="已跳过同步：工作区有未提交更改"
            sync_log("skipped",msg,trigger);return msg
        branch,remote,upstream,merge=tracking()
        start_head=head()
        # Query only the configured remote. Git's fetch refspec updates its remote tracking refs.
        git("fetch","--no-tags","--",remote)
        if not workspace_clean() or head()!=start_head or tracking()!=(branch,remote,upstream,merge):
            msg="已跳过同步：拉取期间工作区或分支发生变化"
            sync_log("skipped",msg,trigger);return msg
        ahead,behind=map(int,git("rev-list","--left-right","--count","HEAD...@{upstream}").split())
        if ahead:
            msg="已跳过同步：本地有未推送提交，需先处理 Git 状态"
            sync_log("skipped",msg,trigger);return msg
        if not behind:
            msg="已同步：当前内容已是最新"
            sync_log("current",msg,trigger);return msg
        # Merge the exact freshly-fetched upstream commit; if a concurrent process has
        # changed HEAD Git must still be able to fast-forward (no merge commit).
        target=git("rev-parse","@{upstream}").strip()
        if not workspace_clean() or head()!=start_head or tracking()!=(branch,remote,upstream,merge):
            msg="已跳过同步：仓库状态已经改变"
            sync_log("skipped",msg,trigger);return msg
        git("merge","--ff-only","--no-edit",target)
        msg="已快进同步 "+str(behind)+" 个提交："+head()[:12]
        sync_log("updated",msg,trigger);return msg
    except (ValueError,OSError,subprocess.TimeoutExpired) as e:
        msg="同步失败："+str(e)[:300]
        sync_log("error",msg,trigger)
        if trigger=="manual":fail(msg)
        return msg
def configure_sync(payload):
    enabled=payload.get("enabled");minutes=payload.get("minutes")
    if type(enabled) is not bool or type(minutes) is not int or minutes not in SYNC_INTERVALS:
        fail("自动同步间隔无效")
    s=sync_state()
    s["enabled"]=enabled;s["minutes"]=minutes
    s["nextRun"]=int(time.time())+minutes*60 if enabled else None
    write_sync(s)
    return "定时同步已启用，每 "+str(minutes)+" 分钟检查一次" if enabled else "定时同步已关闭"
def sync_loop():
    # A daemon thread keeps the configured job alive even if the browser is closed.
    # Every cycle re-reads the persistent setting; one attempt per interval, no retry storm.
    while True:
        time.sleep(5)
        try:
            with LOCK:
                s=sync_state()
                if not s["enabled"] or s["nextRun"]>time.time():continue
                # Persist next deadline before touching Git to avoid repeated immediate retries on restart.
                s["nextRun"]=int(time.time())+s["minutes"]*60
                write_sync(s)
                pull_latest("scheduled")
        except Exception as e:
            # Keep the rest of the bridge available. Config errors fail closed on the next cycle.
            print("BlogStudio sync scheduler: "+type(e).__name__,flush=True)

def canon(action,payload):return digest(json.dumps([action,payload],sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())
COOKIE="__Host-blogstudio_session"
SESSION_TTL=12*60*60
AUTH_LOCK=threading.RLock()
sessions={}
failures=[]
class Handler(BaseHTTPRequestHandler):
    server_version="BlogStudio/2"
    def setup(self):
        super().setup(); self.connection.settimeout(70)
    def log_message(self,*args):pass
    def session(self):
        from http.cookies import SimpleCookie, CookieError
        try:
            c=SimpleCookie();c.load(self.headers.get("Cookie",""))
            t=c[COOKIE].value if COOKIE in c else ""
        except (CookieError,ValueError):return None
        if len(t)!=43 or not re.fullmatch(r"[A-Za-z0-9_-]+",t):return None
        k=digest(t.encode())
        with AUTH_LOCK:
            now=time.monotonic()
            for key,ttl in list(sessions.items()):
                if ttl<=now:sessions.pop(key,None)
            return k if k in sessions else None
    def origin_ok(self,required=False):
        origin=self.headers.get("Origin")
        site=self.headers.get("Sec-Fetch-Site")
        return (origin==ORIGIN or (not required and origin is None)) and site not in ("cross-site","same-site")
    def send(self,status,data=b"",ctype="text/plain; charset=utf-8",headers=None):
        self.send_response(status)
        for k,v in {
            "Content-Type":ctype,"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
            "Referrer-Policy":"same-origin","X-Frame-Options":"DENY",
            "Content-Security-Policy":"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            "Content-Length":str(len(data)),**(headers or {})
        }.items():self.send_header(k,v)
        self.end_headers()
        if data:self.wfile.write(data)
    def reply(self,status,body):
        self.send(status,json.dumps(body,ensure_ascii=False).encode("utf-8"),"application/json; charset=utf-8")
    def redirect(self,path,cookie=None):
        h={"Location":path}
        if cookie is not None:h["Set-Cookie"]=cookie
        self.send(303,headers=h)
    def asset(self,filename,ctype):
        self.send(200,(WEB_ROOT/filename).read_bytes(),ctype)
    def login_page(self,status=200,message="",success=False):
        import html
        page=(WEB_ROOT/"login.html").read_text(encoding="utf-8")
        error=('<div class="'+("login-success" if success else "login-error")+'" role="status">'+html.escape(message)+'</div>') if message else ""
        self.send(status,page.replace("<!-- LOGIN_ERROR -->",error).encode(),"text/html; charset=utf-8")
    def login(self):
        if not self.origin_ok(True):self.login_page(403,"登录请求来源不匹配，请从 HTTPS 工作台页面重新登录。");return
        try:
            if self.headers.get("Content-Type","").split(";")[0]!="application/x-www-form-urlencoded":raise ValueError()
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=4096:raise ValueError()
            ps=parse_qs(self.rfile.read(length).decode("utf-8"),max_num_fields=4).get("password",[""])[0]
        except (ValueError,UnicodeError):
            self.login_page(400,"登录请求无效");return
        with AUTH_LOCK:
            now=time.monotonic()
            failures[:]=[t for t in failures if now-t<120]
            if len(failures)>=8:
                self.login_page(429,"登录尝试过多，请两分钟后重试");return
            if not password_matches(ps,PASSWORD_RECORD):
                failures.append(now);self.login_page(401,"管理密码错误");return
            for k,ttl in list(sessions.items()):
                if ttl<=now:sessions.pop(k,None)
            if len(sessions)>=32:sessions.pop(min(sessions,key=sessions.get),None)
            old=self.session()
            if old:sessions.pop(old,None)
            token=secrets.token_urlsafe(32)
            sessions[digest(token.encode())]=now+SESSION_TTL
        self.redirect("/",COOKIE+"="+token+"; Path=/; Max-Age="+str(SESSION_TTL)+"; Secure; HttpOnly; SameSite=Strict")
    def logout(self):
        if not self.origin_ok(True):self.reply(403,{"ok":False,"error":"Origin 不匹配"});return
        s=self.session()
        if s:
            with AUTH_LOCK:sessions.pop(s,None)
        self.redirect("/login",COOKIE+"=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict")
    def change_password(self):
        global PASSWORD_RECORD
        session=self.session()
        if not session:self.reply(401,{"ok":False,"error":"请先登录"});return
        if not self.origin_ok(True):self.reply(403,{"ok":False,"error":"Origin 不匹配"});return
        try:
            if self.headers.get("Content-Type","").split(";")[0]!="application/json":raise ValueError()
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=16384:raise ValueError()
            body=json.loads(self.rfile.read(n))
            if not isinstance(body,dict) or body.get("confirmed") is not True:raise ValueError()
            current=body.get("current");new=body.get("new");again=body.get("confirm")
        except (ValueError,TypeError,UnicodeError):
            self.reply(400,{"ok":False,"error":"无效的修改请求，请确认操作"});return
        if not valid_password(new):
            self.reply(400,{"ok":False,"error":"新密码必须为 8–256 个字符，且首尾无空白"});return
        if not isinstance(again,str) or not hmac.compare_digest(new.encode("utf-8"),again.encode("utf-8")):
            self.reply(400,{"ok":False,"error":"两次输入的新密码不一致"});return
        with LOCK,AUTH_LOCK:
            if self.session()!=session:
                self.reply(401,{"ok":False,"error":"会话已失效，请重新登录"});return
            now=time.monotonic();failures[:]=[t for t in failures if now-t<120]
            if len(failures)>=8:
                self.reply(429,{"ok":False,"error":"尝试过多，请两分钟后重试"});return
            if not password_matches(current,PASSWORD_RECORD):
                failures.append(now);self.reply(400,{"ok":False,"error":"原密码错误"});return
            if hmac.compare_digest(current.encode("utf-8"),new.encode("utf-8")):
                self.reply(400,{"ok":False,"error":"新密码不能与原密码相同"});return
            try:PASSWORD_RECORD=persist_password(new)
            except (OSError,ValueError):
                self.reply(500,{"ok":False,"error":"密码保存失败，请检查 FNOS 密码目录写权限"});return
            sessions.clear();tickets.clear();failures.clear()
        self.send(200,json.dumps({"ok":True,"message":"密码已修改，请使用新密码重新登录"},ensure_ascii=False).encode("utf-8"),"application/json; charset=utf-8",{"Set-Cookie":COOKIE+"=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict"})
    def do_OPTIONS(self):
        self.reply(405,{"ok":False,"error":"仅支持同源访问"})
    def run_api(self):
        session=self.session()
        if not session:self.reply(401,{"ok":False,"error":"请先登录"});return
        if not self.origin_ok(self.command=="POST"):self.reply(403,{"ok":False,"error":"Origin 不匹配"});return
        url=urlsplit(self.path);args=parse_qs(url.query)
        try:
            if self.command=="GET" and url.path=="/api/cover":
                with LOCK: image=cover_content(args.get("path",[""])[0])
                if image is None:self.reply(404,{"ok":False,"error":"文章没有可用的本地封面"});return
                data,ctype=image
                self.send(200,data,ctype,{"Cross-Origin-Resource-Policy":"same-origin"})
                return
            with LOCK:
                # Revalidate after waiting for the operation lock; a password change may revoke this session.
                if self.session()!=session:self.reply(401,{"ok":False,"error":"会话已失效，请重新登录"});return
                path=url.path
                if self.command=="GET":
                    if path=="/api/status":result={"status":get_status()}
                    elif path=="/api/article":result=article(args.get("path",[""])[0])
                    elif path=="/api/diff":result={"diff":diff(args.get("path",[""])[0])}
                    else:fail("未知 API")
                else:
                    if self.headers.get("Content-Type","").split(";")[0]!="application/json":fail("仅接受 JSON")
                    length=int(self.headers.get("Content-Length","0"))
                    if length<=0 or length>MAX_BODY:fail("请求大小不合法")
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):fail("无效请求")
                    a=body.get("action");p=body.get("payload")
                    for t,entry in list(tickets.items()):
                        if entry[0]<time.monotonic():tickets.pop(t,None)
                    if path=="/api/prepare":
                        if len(tickets)>=50:fail("过多待确认操作，请稍后再试")
                        snap=snapshot(a,p);ticket=secrets.token_urlsafe(30)
                        tickets[ticket]=(time.monotonic()+90,canon(a,p),snap,session);result={"ticket":ticket}
                    elif path=="/api/execute":
                        ticket=body.get("ticket")
                        entry=tickets.pop(ticket,None)
                        if not entry or entry[0]<time.monotonic() or entry[1]!=canon(a,p) or entry[3]!=session:fail("确认票据无效、过期或已使用")
                        if snapshot(a,p)!=entry[2]:fail("仓库状态已变化，请刷新后再次确认")
                        result={"message":operation(a,p)}
                    else:fail("未知 API")
            self.reply(200,{"ok":True,**result})
        except (ValueError,OSError,subprocess.TimeoutExpired,UnicodeError,TypeError,KeyError) as e:
            self.reply(400,{"ok":False,"error":str(e)[:400]})
        except Exception:
            self.reply(500,{"ok":False,"error":"桥接器内部错误，请检查 FNOS 日志"})
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=="/healthz":
            self.reply(200,{"ok":True,"service":"blog-bridge"});return
        if path=="/style.css":self.asset("style.css","text/css; charset=utf-8");return
        if path=="/login":
            if self.session():self.redirect("/")
            else:
                changed=parse_qs(urlsplit(self.path).query).get("changed")==["1"]
                self.login_page(message="请使用新密码重新登录。" if changed else "",success=changed)
            return
        if path in ("/","/index.html","/app.js"):
            if not self.session():
                self.redirect("/login");return
            if path=="/app.js":self.asset("app.js","text/javascript; charset=utf-8")
            else:self.asset("index.html","text/html; charset=utf-8")
            return
        if path.startswith("/api/"):self.run_api();return
        self.reply(404,{"ok":False,"error":"页面不存在"})
    def do_POST(self):
        path=urlsplit(self.path).path
        if path=="/login":self.login();return
        if path=="/logout":self.logout();return
        if path=="/api/password/change":self.change_password();return
        if path.startswith("/api/"):self.run_api();return
        self.reply(404,{"ok":False,"error":"页面不存在"})
if __name__=="__main__":
    addr=os.environ.get("BLOG_BRIDGE_BIND","127.0.0.1")
    port=int(os.environ.get("BLOG_BRIDGE_PORT","18779"))
    print("Blog Bridge listening on",addr,port,"content root:",ROOT,flush=True)
    server=ThreadingHTTPServer((addr,port),Handler)
    threading.Thread(target=sync_loop,name="blogstudio-sync",daemon=True).start()
    server.serve_forever()
