# GitHub 代码搜索语法配方（code-search-syntax）

本篇是 `github-search/SKILL.md` 第 3 步「路线二：搜代码内容」的语法与配方参考。回答一个问题：**写一条能命中的代码检索式，以及它该走哪个通道执行。** 命令与额度口径以 `github-search/SKILL.md` 为准，本篇不重复命令。

官方权威来源（变动较慢，仍建议当场核对）：
- 语法：`docs.github.com` → Search on GitHub → GitHub Code Search → **Code search syntax**
- 限制与 fork 口径：GitHub Code Search → **About / limitations**、**Searching code**

> 重要前提：代码搜索的语法/限定符**只适用于代码搜索**。搜 issue、用户、讨论、仓库用的限定符与本文不同，不通用。

---

## 0 三个执行通道（先选通道，再写检索式）

| 通道 | 入口 | 引擎 | 支持完整语法（正则/`symbol:`/`in:`）？ | 额度 |
|---|---|---|---|---|
| **A** | `"$GH" search code <词> [--repo/--owner/--language/--extension/--filename/--match]` | 旧引擎（CLI 帮助原文 "legacy GitHub code search engine"） | **不支持正则**，结果可能与网页不一致 | 走 `search` 桶（带 token 30/min） |
| **B** | `"$GH" api "search/code?q=<URL编码的检索式>"` | 与网页同一套新引擎 | **支持全部**（正则、`symbol:`、`in:`、布尔、限定符） | 独立 `code_search` 桶（带 token 实测 10/min；匿名 401） |
| **C** | 登录 Web：`github.com/search?q=<检索式>&type=code` | 新引擎 | 支持全部 | 同上（登录态） |

**规则**：
- 简单词 + 一两个限定（`--repo`/`--language`/`--extension`）→ 走 **A** 最省事。
- 检索式里含**正则（`/…/`）、`symbol:`、`in:`、`OR` 布尔、`path:` 正则** → 一律走 **B** 或 **C**；塞进 A 的命令行会被旧引擎按字面或静默降级，结果不可信。
- 通道 B 的 `q` 里特殊字符需 URL 编码（`:`→`%3A`、`/`→`%2F`、空格→`+`、`(`→`%28`、`|`→`%7C`、`$`→`%24`、`\`→`%5C`）。
- 通道 B/C 单次结果上限 100 条（5 页），**不支持排序**；要全量自排序见第 5 节兜底。

---

## 1 四层语法

### 第一层：裸词 / 精确串 / 转义
- **裸词**同时匹配**文件内容或文件路径**：`http-push` 既匹配路径 `docs/http-push.txt`（即使内容不含该词），也匹配含该词的任何文件。
- **空格 = AND**：`sparse index` ≡ `sparse AND index`，顺序无关。
- **引号 = 精确串**（含空格）：`"sparse index"`；限定符内也可用引号：`language:"protocol buffers"`。
- **转义**：查含引号的代码用 `\"`（如 `"name = \"tensorflow\""`）；查含反斜杠用 `\\`。仅 `\"` 与 `\\` 两个序列被识别，**其余反斜杠原样保留**（如 `\` 后跟非 `"``\` 就原样进查询）。

### 第二层：布尔
- 运算符 `AND` / `OR` / `NOT`；相邻裸词默认 `AND`。
- 括号分组：`(language:ruby OR language:python) AND NOT path:"/tests/"`。
- 排除：`"fatal error" NOT path:__testing__`。

### 第三层：正则
- 用斜杠包裹：`/sparse.*index/`。
- 大小写：默认不敏感；强制敏感用 `/(?-i)True/`。
- 正则内 `/` 要转义为 `\/`（如查 `App/src` 目录：`/^App\/src\//`）。
- `\n`=换行、`\t`=制表符、`\x{hhhh}`=Unicode 转义。
- **不支持 look-around 断言**（无前瞻/后顾）。

### 第四层：限定符（全表）

| 限定符 | 作用 | 注意 |
|---|---|---|
| `repo:owner/name` | 锁单仓，**必须完整 owner/name** | 不支持正则/部分匹配；多仓用 `repo:a OR repo:b` |
| `org:name` | 锁组织 | 完整名；不支持部分匹配 |
| `user:name` | 锁个人账号 | 完整名 |
| `enterprise:name` | 锁企业（仅企业内组织仓，不含个人仓） | 企业版 |
| `language:x` | 按语言 | 名称以 github-linguist 的 `languages.yml` 为准 |
| `license:x` | 按许可证/族 | 如 `MIT`、`Apache-2.0`、`CC` |
| `path:x` | 匹配文件路径（非内容） | 支持有限 glob 与正则，见下 |
| `symbol:x` | 查**符号定义**（Tree-sitter 解析） | 只查定义不查引用；非所有语言全支持，见下 |
| `content:x` | 严格只匹配**内容**（不匹配路径） | 默认裸词是"内容或路径"，用 `content:` 收窄到内容 |
| `is:x` | 按仓库属性 | 取值 `archived`/`fork`/`vendored`/`generated`；可 `NOT` 反转（`NOT is:archived`、`NOT is:fork`） |
| `in:file` / `in:path` / `in:file,path` | 限定命中在内容 / 路径 / 二者 | 源码检索需至少带一个词（`filename:` 例外） |
| `filename:x` / `extension:x` | 按文件名 / 扩展名 | `filename:` 可单独成查询 |
| `fork:only` / `fork:true` | 只搜 fork | 见第 4 节 fork 条件 |

**`path:` 的 glob 与正则**：
- glob：`path:*.txt`（任意 `txt`）、`path:src/*.js`（`*` 不跨 `/`，只匹配 `src` 直接后代）、加 `/` 前缀锚定开头（`path:/src/*.js`）、`**` 跨子目录（`path:/src/**/*.js`）、`?` 单字符（`path:*.a?c`）。
- 正则：`path:/(^|\/)README\.md$/`（`.` 要转义）。
- **坑（实测）**：`path:` 正则/glob **独立成查询常回 0**（官方要求源码检索至少带一个词），要配一个词或 `repo:`/`filename:` 收窄，例如 `repo:cli/cli path:src/*.tsx`。

**`symbol:` 支持的语言**（Tree-sitter，官方清单）：Bash、C、C#、C++、CodeQL、Elixir、Go、JSX、Java、JavaScript、Lua、PHP、Protocol Buffers、Python、R、Ruby、Rust、Scala、Starlark、Swift、TypeScript。类方法前缀可用（如 Go `symbol:Maint.deleteRows`、Rust `symbol:Maint::deleteRows`）；符号也吃正则（`language:rust symbol:/^String::to_.*/`）。**只覆盖定义，不覆盖调用/引用。**

---

## 2 可直接抄的配方库

> 标注 ✅=通道 B/C 可用；🚫=CLI(A) 旧引擎会降级，勿用。

```text
repo:owner/name "connection refused"              ✅  锁仓 + 精确串
content:"feature flag"                            ✅  只匹配内容、不匹配路径
language:go symbol:WithContext                    ✅🚫  查定义而非调用处（正则/符号走 B/C）
org:acme language:typescript path:src/api "Authorization"
                                                  ✅  组织 + 语言 + 路径 + 精确串
"fatal error" NOT path:tests                      ✅  命中串 + 排除目录
path:/src/.*\.tsx$/ /fn \w+_test/                ✅🚫  path 正则 + 内容正则（配 repo:/词，勿独立）
in:file,path "feature flag"                       ✅  同词在内容或路径都命中
repo:cli/cli in:path main                         ✅  只按路径匹配
log4j fork:only                                  ✅  只搜 fork（满足 fork 条件者）
README.md path:/(^|\/)README\.md$/                ✅🚫  精确文件名正则（配词或 repo:）
```

**写配方自查**：含 `/…/`、`symbol:`、`in:`、`OR`、`path:` 正则 → 用通道 B/C；只有裸词 + `--repo/--language/--extension` → 可用通道 A。

---

## 3 引擎差异对照（A vs B/C）

| 能力 | 通道 A（CLI 旧引擎） | 通道 B/C（REST/Web 新引擎） |
|---|---|---|
| 裸词 / 精确串 / `AND OR NOT` | 支持 | 支持 |
| 限定符 `repo/org/language/...` | 支持（也可当自由词传） | 支持 |
| **正则 `/…/`** | **不支持**（按字面或静默降级） | 支持 |
| `symbol:` | 不支持 | 支持（仅定义） |
| `in:` / `content:` | 部分/不稳 | 支持 |
| 结果一致性 | 可能与网页不一致 | 与网页一致 |
| 排序 | 无 | 无（100 条上限） |

**结论**：配方里凡出现正则/`symbol:`/`in:`/布尔 `OR`/`path:` 正则，**一律走 B 或 C**；A 只留给"简单词 + 一两个过滤参数"。

---

## 4 官方限制清单（检索前先知道哪些搜不到）

**通用（默认分支）**
- 只索引**默认分支**；非默认分支的代码不在结果里。
- **存档仓库不可搜**。
- **fork 条件**：fork 仅在「star 多于父仓 **且** fork 创建后至少有一次推送提交」时才被索引；要显式搜 fork 加 `fork:true` 或 `fork:only`，否则默认不纳入。
- 查询长度上限 **1000 字符**；结果上限 **100 条**（5 页），**不支持排序**。

**文件级（两代引擎数字不同，按引擎代别记）**
- 新引擎（Web/REST）：空文件与 **>350 KiB** 的文件被排除；**>1024 字符**的行被截断；**超过一行 >4096 字节**的文件被排除；仅 **UTF-8**；二进制（PDF 等）排除；vendored/generated 代码排除；超大仓库可能整体不索引；**不支持穷尽式搜索**。
- 旧口径（Enterprise 3.19 / 部分 CLI）：仅 **<5 MB** 文件可搜；每文件**前 500 KB** 可搜；仓库**文件数 <500,000** 才可搜；专用+内部仓库最多 4,000 个（取最近 10,000 个私/内部仓中更新的）；**同一文件最多展示 2 个片段**（文件内可能更多命中）。

**`path:` 重复**：`path:` 命中多仓相同内容时只显示少数，页面底部点 **Show identical files** 展开全部。

**`symbol:`**：只查定义不查引用，且非所有语言/符号类型全覆盖。

---

## 5 全量兜底：搜不全就 clone 再本地 grep

代码搜索**不支持穷尽式搜索**、有 100 条上限、且对超大/多行超长文件有截断。要**查全量**（尤其已知单一仓、要逐条核对）：

```bash
git clone --depth 1 <owner/repo> && cd <repo>
# 精确串 / 正则 / 多模式，逐行带行号
git grep -n -e "connection refused" .
# 或用 ripgrep（更快、跨模式、尊重 .gitignore）
rg -n "connection refused" .
rg -n -e "feature flag" -g '*.go' .
```

判据：**跨仓探索、看别人怎么实现** → 走 Web/REST 代码搜索（通道 B/C）；**单仓全量核对、逐行取证** → clone 后 `git grep -n` / `rg`。两者不互替：前者给"命中在哪"，后者给"全量且可复核"。
