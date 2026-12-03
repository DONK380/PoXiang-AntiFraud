"""反诈话术 RAG 知识库（ChromaDB，纯内存，不落盘）。

设计要点：
- 知识库以代码内置常量形式随仓库分发，启动时自动灌入 ChromaDB **内存实例**，
  不读取也不生成 ``chroma_db/`` 目录，避免把本地向量库提交到仓库；
- 使用自实现的字符 n-gram 哈希向量（无需下载 embedding 模型），
  完全离线可用，云端冷启动无需等待模型拉取；
- 若 ChromaDB 不可用（安装失败 / 版本冲突），自动降级为纯 Python 词法检索，
  保证蜜罐工作流不会因为向量库问题中断。
"""

from __future__ import annotations

import hashlib
import math
from functools import lru_cache
from typing import Dict, List, Optional

try:  # ChromaDB 为可选重依赖，缺失时降级
    import chromadb
    from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
    from chromadb.config import Settings

    CHROMA_AVAILABLE = True
    _CHROMA_ERROR = ""
except Exception as exc:  # pragma: no cover - 仅依赖缺失时触发
    chromadb = None  # type: ignore[assignment]
    Documents = Embeddings = object  # type: ignore[misc,assignment]
    EmbeddingFunction = object  # type: ignore[misc,assignment]
    Settings = None  # type: ignore[assignment]
    CHROMA_AVAILABLE = False
    _CHROMA_ERROR = "{}: {}".format(type(exc).__name__, exc)

COLLECTION_NAME = "poxiang_counter_scripts"
EMBED_DIM = 512

# ---------------------------------------------------------------------------
# 知识库语料：34 条高发诈骗场景 + 反制话术
# ---------------------------------------------------------------------------

KNOWLEDGE: List[Dict] = [
    {
        "id": "SC-01",
        "scene": "AI 换脸冒充熟人视频借钱",
        "risk": "high",
        "scammer": "视频里是熟人本人的脸和声音，寒暄两句后说家里出事急需周转，要求马上转账。",
        "counter": "先让对方摸鼻子、侧头 45 度，观察鼻翼和侧脸边缘是否撕裂；再问只有本人知道的旧事；嘴上答应，但坚持“我这边信号不好，您把卡号发我，我让儿子帮我转”。",
        "tags": "AI换脸,熟人借钱,视频通话,物理破防",
    },
    {
        "id": "SC-02",
        "scene": "AI 语音克隆冒充子女求救",
        "risk": "high",
        "scammer": "电话里是子女的声音，哭着说被人扣住或出车祸，旁边有人催着要钱。",
        "counter": "故意说错一个只有家里人才知道的细节（比如小名、宠物名），看对方是否纠正；同时说“我马上转，你先把收款卡号和姓名报给我，我记一下”。",
        "tags": "AI语音,冒充子女,紧急求助,声纹克隆",
    },
    {
        "id": "SC-03",
        "scene": "冒充老板要求财务紧急转账",
        "risk": "high",
        "scammer": "微信/钉钉上领导头像发消息，说在开会不方便接电话，让先付一笔合同保证金到指定账户。",
        "counter": "以“财务制度要走审批”为由拖时间，反复确认“是哪个合同、对方全称是什么、开户行哪家”，把账号、户名、统一社会信用代码都套出来后再核实。",
        "tags": "冒充老板,财务转账,合同保证金,冒充领导",
    },
    {
        "id": "SC-04",
        "scene": "冒充公检法要求转入安全账户",
        "risk": "high",
        "scammer": "自称市公安局经侦支队，称身份证被冒用开立涉案账户，要求把钱转到“安全账户”核查，核查后原路退回。",
        "counter": "扮演慌张的老年人，反复问“安全账户是谁的户名、开户行在哪、能不能让我儿子陪着去银行”，把收款账号、户名、办案单位全问清楚。",
        "tags": "冒充公检法,安全账户,涉案,资金核查",
    },
    {
        "id": "SC-05",
        "scene": "伪造通缉令与洗钱指控",
        "risk": "high",
        "scammer": "发来带公章的“逮捕令”“通缉令”图片，称涉嫌洗钱，要求下载会议软件接受远程审讯并共享屏幕。",
        "counter": "假装不会操作，让对方一步步教，借机问清“文书编号、办案警官姓名警号、涉案金额”，并强调“我只会去银行柜台转，您把卡号发我”。",
        "tags": "通缉令,洗钱,屏幕共享,远程审讯",
    },
    {
        "id": "SC-06",
        "scene": "刷单返利先小赚后大亏",
        "risk": "high",
        "scammer": "拉进任务群，前几单小额返利秒到账，随后要求垫付大额“连单任务”，称完成任务一并返还。",
        "counter": "装作贪小便宜但很谨慎，反复问“垫付的钱打到哪个账户、是不是公司账户、能不能先返上一单”，套取收款账户与平台链接。",
        "tags": "刷单,返利,垫付,任务群",
    },
    {
        "id": "SC-07",
        "scene": "虚假投资理财导师带单",
        "risk": "high",
        "scammer": "自称私募导师，展示盈利截图，诱导下载内部 APP 入金，前期可小额提现。",
        "counter": "扮演什么都不懂但有钱的退休老人，追问“入金是转到平台还是转给财务个人、收款户名是谁、APP 从哪下载”，把收款账号和下载链接套出来。",
        "tags": "虚假投资,导师带单,内部APP,入金",
    },
    {
        "id": "SC-08",
        "scene": "杀猪盘婚恋诱导投资",
        "risk": "high",
        "scammer": "婚恋网站认识的“成功人士”，长期嘘寒问暖后带玩博彩或理财平台，称有内幕漏洞。",
        "counter": "保持暧昧但不投钱，反复问“你自己投了多少、平台叫什么、充值找谁”，把平台网址、客服联系方式、收款账户都记下来。",
        "tags": "杀猪盘,婚恋,博彩,内幕",
    },
    {
        "id": "SC-09",
        "scene": "验证码诱导盗刷",
        "risk": "high",
        "scammer": "冒充平台客服，称误开会员要退款，要求提供手机收到的短信验证码完成“核销”。",
        "counter": "装作看不清短信，反复让对方念“验证码是几位、发件人是谁、退款退到哪张卡”，并说“我让我女儿帮我看手机”，拖延并记录对方号码。",
        "tags": "验证码,盗刷,退款,客服",
    },
    {
        "id": "SC-10",
        "scene": "屏幕共享与远程控屏",
        "risk": "high",
        "scammer": "以“指导操作”“核查资金”为由，要求安装会议软件并开启屏幕共享或远程控制。",
        "counter": "假装不会装软件，让对方报“软件全名、会议号、下载链接”，并说“我这部老年机装不了，您把步骤发短信给我”，全程不共享屏幕。",
        "tags": "屏幕共享,远程控制,会议软件,指导操作",
    },
    {
        "id": "SC-11",
        "scene": "冒充客服退款理赔",
        "risk": "medium",
        "scammer": "称商品质量问题可三倍赔付，要求先开通“理赔通道”并缴纳保证金。",
        "counter": "扮演糊涂用户，反复确认“赔付款从哪个账户出、保证金交给谁、工号多少”，把对方提供的收款方式记录下来。",
        "tags": "客服退款,理赔,保证金,三倍赔付",
    },
    {
        "id": "SC-12",
        "scene": "冒充快递丢失赔付",
        "risk": "medium",
        "scammer": "短信称快递丢失可赔付，附带链接要求填写银行卡号和验证码。",
        "counter": "不点链接，回复“我不会填，你把要填的内容念给我，我记下来去网点问”，借机获取对方电话与工号。",
        "tags": "快递赔付,短信链接,钓鱼,银行卡",
    },
    {
        "id": "SC-13",
        "scene": "冒充银行风控称账户涉案",
        "risk": "high",
        "scammer": "自称银行风控部门，称账户异常涉及洗钱，需转入“监管账户”自证清白。",
        "counter": "坚持只去柜台办理，反复问“监管账户户名、开户行、账号多少、是不是你们银行的公共账户”，把账号完整记下。",
        "tags": "银行风控,监管账户,洗钱,账户异常",
    },
    {
        "id": "SC-14",
        "scene": "冒充税务稽查要求补税",
        "risk": "medium",
        "scammer": "称企业存在偷漏税，需立即补缴税款到指定账户，否则移交稽查。",
        "counter": "以财务请假为由拖延，索要“税务事项通知书编号、稽查人员姓名、缴款账户”，并称“我们只对公转账”。",
        "tags": "税务稽查,补税,对公转账,企业",
    },
    {
        "id": "SC-15",
        "scene": "冒充军警采购物资",
        "risk": "high",
        "scammer": "自称部队后勤采购，要大额订货但要求先垫付“厂家保证金”。",
        "counter": "表现出想接单的兴奋，追问“部队番号、采购清单、厂家联系人、保证金打到哪个账户”，把收款信息套全。",
        "tags": "军警采购,垫付,保证金,大额订单",
    },
    {
        "id": "SC-16",
        "scene": "虚假征信修复与注销校园贷",
        "risk": "high",
        "scammer": "称学生时代开通过校园贷，不注销会影响征信，需把额度转出做“清零”。",
        "counter": "装作很怕影响征信，反复问“清零转到哪个账户、是不是平台对公账户、能不能到人民银行窗口办”，套取账号。",
        "tags": "征信修复,校园贷,注销,清零",
    },
    {
        "id": "SC-17",
        "scene": "裸聊敲诈与隐私勒索",
        "risk": "high",
        "scammer": "诱导视频裸聊并录屏，随后以群发通讯录要挟转账。",
        "counter": "立即停止互动、保存聊天记录与对方账号，不做任何转账；可假意周旋“我需要时间凑钱，你先给个收款账号”，为报警争取时间。",
        "tags": "裸聊,敲诈,录屏,隐私",
    },
    {
        "id": "SC-18",
        "scene": "虚假中奖与抽奖手续费",
        "risk": "medium",
        "scammer": "称抽中大奖，需先交个人所得税或手续费才能领奖。",
        "counter": "扮演老实人，反复确认“奖品从哪发、税费交给哪个单位、收款户名是什么”，并称“我让儿子陪我去银行交”。",
        "tags": "中奖,手续费,税费,领奖",
    },
    {
        "id": "SC-19",
        "scene": "机票退改签赔付",
        "risk": "medium",
        "scammer": "短信称航班取消可赔付，要求提供银行卡并缴纳改签费。",
        "counter": "不点链接，回拨官方客服核实；对来电者说“你把改签费收款账户和工号发我短信”，留存证据。",
        "tags": "机票退改,航班取消,赔付,钓鱼短信",
    },
    {
        "id": "SC-20",
        "scene": "ETC 异常与社保停用短信",
        "risk": "medium",
        "scammer": "短信称 ETC 失效、社保卡停用，附链接要求重新认证并填写银行卡。",
        "counter": "不点击链接，回复“我去网点办”，并把短信号码、链接完整截图保存；可假意询问“认证要填哪些信息”。",
        "tags": "ETC,社保,短信认证,钓鱼",
    },
    {
        "id": "SC-21",
        "scene": "冒充房东收取房租",
        "risk": "medium",
        "scammer": "用新号码自称房东，称换卡了，要求本月房租打到新账户。",
        "counter": "坚持按原合同账户支付，回复“我先跟嫂子确认一下”，并索要“新卡号、户名、开户行”，再当面核实。",
        "tags": "冒充房东,换卡,房租,转账",
    },
    {
        "id": "SC-22",
        "scene": "冒充子女车祸急救要手术费",
        "risk": "high",
        "scammer": "自称医院急诊，称子女车祸需立即手术，要求先打款。",
        "counter": "先打子女本人电话核实；对来电者说“我马上筹钱，你把医院全称、科室、主刀医生、收款账户发我”，套取账号。",
        "tags": "车祸,急救,手术费,冒充医院",
    },
    {
        "id": "SC-23",
        "scene": "假冒 HR 招聘收取入职押金",
        "risk": "medium",
        "scammer": "高薪招聘，面试通过后要求交服装费、体检费、培训费。",
        "counter": "表现出很想入职，问清“公司全称、统一社会信用代码、收费依据、收款账户”，并称“我到公司现场交”。",
        "tags": "招聘,押金,培训费,高薪",
    },
    {
        "id": "SC-24",
        "scene": "游戏账号交易与代练诈骗",
        "risk": "low",
        "scammer": "称高价收购账号，要求到指定平台交易并缴纳解冻费。",
        "counter": "坚持走官方平台，追问“平台网址、客服工号、解冻费交给谁”，把链接和收款方式留存。",
        "tags": "游戏账号,代练,解冻费,交易平台",
    },
    {
        "id": "SC-25",
        "scene": "虚假网贷解冻费",
        "risk": "high",
        "scammer": "下载贷款 APP 后显示放款成功但卡号填错被冻结，需缴纳解冻费。",
        "counter": "扮演急着用钱的人，反复问“解冻费打给谁、能不能从贷款里扣、你们公司全称是什么”，套取收款账户。",
        "tags": "网贷,解冻费,卡号错误,放款",
    },
    {
        "id": "SC-26",
        "scene": "冒充律师法务追债",
        "risk": "medium",
        "scammer": "称有逾期债务已进入诉讼，要求先付“撤诉费”。",
        "counter": "要求对方出示“律所全称、执业证号、委托方、案号”，并称“我只对公转账，把律所账户发我”。",
        "tags": "律师,追债,撤诉费,法务",
    },
    {
        "id": "SC-27",
        "scene": "假冒医院体检报告异常",
        "risk": "medium",
        "scammer": "称体检发现重疾，推荐“专家”并推销高价药，要求先付款。",
        "counter": "坚持去三甲医院复诊，追问“医院全称、科室、医生姓名、药品批号、收款账户”，不轻信电话诊断。",
        "tags": "体检,重疾,专家,高价药",
    },
    {
        "id": "SC-28",
        "scene": "跨境电商代运营承诺高回报",
        "risk": "medium",
        "scammer": "称代运营店铺保底月入数万，先交服务费和货款。",
        "counter": "装作很心动，问清“公司全称、合同条款、服务费收款账户、退款条件”，并要求先看营业执照。",
        "tags": "跨境电商,代运营,服务费,保底收益",
    },
    {
        "id": "SC-29",
        "scene": "冒充熟人换号短信借钱",
        "risk": "medium",
        "scammer": "短信自称老同学换号了，寒暄后开口借几千块周转。",
        "counter": "不存新号，用旧号回拨核实；回复“我转你可以，把你现在的卡号和户名发我”，顺手留存证据。",
        "tags": "换号,熟人借钱,短信,老同学",
    },
    {
        "id": "SC-30",
        "scene": "虚假慈善救灾募捐",
        "risk": "low",
        "scammer": "灾情期间发布募捐二维码，称款项直达灾区。",
        "counter": "只通过官方慈善平台捐赠，追问“募捐机构全称、公开募捐资格证书编号、收款账户”，对私户一律拒绝。",
        "tags": "慈善,募捐,二维码,灾区",
    },
    {
        "id": "SC-31",
        "scene": "冒充客服关闭百万保障",
        "risk": "high",
        "scammer": "称误开通“百万保障”，不关闭每月自动扣费，需按指引关闭并验证余额。",
        "counter": "装作不会操作，反复问“关闭入口在哪、为什么要验余额、验证要转到哪个账户”，坚决不转账。",
        "tags": "百万保障,自动扣费,客服,验资",
    },
    {
        "id": "SC-32",
        "scene": "冒充运营商积分兑换",
        "risk": "low",
        "scammer": "短信称积分即将清零，可兑换礼品，附钓鱼链接。",
        "counter": "不点链接，登录官方 APP 核实；回复“你把我当前积分和兑换地址发我”，保留短信号码。",
        "tags": "积分兑换,运营商,钓鱼链接,清零",
    },
    {
        "id": "SC-33",
        "scene": "冒充公检法要求下载安全软件",
        "risk": "high",
        "scammer": "要求安装“安全防护”APP 并输入银行卡做资金清查。",
        "counter": "称自己只会用老年机，请对方把“软件名称、下载地址、清查流程”发短信，借机获取链接与联系方式。",
        "tags": "安全软件,资金清查,下载APP,公检法",
    },
    {
        "id": "SC-34",
        "scene": "AI 数字人直播荐股",
        "risk": "medium",
        "scammer": "直播间“分析师”口型与声音略不同步，诱导加入内部群购买“原始股”。",
        "counter": "要求连麦让对方做摸鼻子、侧头动作；追问“机构名称、投顾牌照编号、收款账户”，并称“我只走银行三方存管”。",
        "tags": "数字人,直播荐股,原始股,投顾",
    },
]


def _doc_text(item: Dict) -> str:
    return "场景：{scene}\n骗子话术：{scammer}\n反制策略：{counter}\n关键词：{tags}".format(**item)


def _bigrams(text: str) -> List[str]:
    clean = "".join(ch for ch in text if not ch.isspace())
    return [clean[i : i + 2] for i in range(max(0, len(clean) - 1))]


if CHROMA_AVAILABLE:

    class HashingEmbeddingFunction(EmbeddingFunction):  # type: ignore[misc]
        """字符 2/3-gram 哈希向量：无需下载模型，离线可用，适配中文短文本检索。"""

        def __init__(self, dim: int = EMBED_DIM) -> None:
            self.dim = dim

        def __call__(self, input: Documents) -> Embeddings:  # noqa: A002 - Chroma 接口签名
            vectors = []
            for text in input:
                vec = [0.0] * self.dim
                clean = "".join(ch for ch in str(text).lower() if not ch.isspace())
                for n in (2, 3):
                    for i in range(max(0, len(clean) - n + 1)):
                        gram = clean[i : i + n]
                        digest = hashlib.md5(gram.encode("utf-8")).hexdigest()
                        vec[int(digest[:8], 16) % self.dim] += 1.0
                norm = math.sqrt(sum(v * v for v in vec)) or 1.0
                vectors.append([v / norm for v in vec])
            return vectors

        @staticmethod
        def name() -> str:
            return "poxiang-hash-ngram"

        def get_config(self) -> dict:
            return {"dim": self.dim}

        @staticmethod
        def build_from_config(config: dict) -> "HashingEmbeddingFunction":
            return HashingEmbeddingFunction(int((config or {}).get("dim", EMBED_DIM)))


class RagStore:
    """反诈话术检索门面：优先 ChromaDB，失败自动降级为词法检索。"""

    def __init__(self) -> None:
        self.backend = "fallback"
        self._collection = None
        self._client = None
        self._error = _CHROMA_ERROR
        if CHROMA_AVAILABLE:
            try:
                self._client = chromadb.EphemeralClient(
                    settings=Settings(anonymized_telemetry=False, allow_reset=True)
                )
                self._collection = self._client.get_or_create_collection(
                    name=COLLECTION_NAME,
                    embedding_function=HashingEmbeddingFunction(),
                    metadata={"hnsw:space": "cosine"},
                )
                if self._collection.count() < len(KNOWLEDGE):
                    self._collection.add(
                        ids=[item["id"] for item in KNOWLEDGE],
                        documents=[_doc_text(item) for item in KNOWLEDGE],
                        metadatas=[
                            {
                                "scene": item["scene"],
                                "risk": item["risk"],
                                "tags": item["tags"],
                            }
                            for item in KNOWLEDGE
                        ],
                    )
                self.backend = "chromadb"
            except Exception as exc:  # Chroma 运行时异常也不能拖垮应用
                self._error = "{}: {}".format(type(exc).__name__, exc)
                self._collection = None

    # -- 查询 ---------------------------------------------------------------

    def search(self, query: str, top_k: int = 3) -> List[Dict]:
        query = (query or "").strip()
        if not query:
            return []
        if self._collection is not None:
            try:
                res = self._collection.query(query_texts=[query], n_results=max(1, top_k))
                out = []
                docs = res.get("documents", [[]])[0]
                metas = res.get("metadatas", [[]])[0]
                ids = res.get("ids", [[]])[0]
                distances = res.get("distances", [[]])[0] if res.get("distances") else []
                for idx, doc in enumerate(docs):
                    meta = metas[idx] if idx < len(metas) else {}
                    out.append(
                        {
                            "id": ids[idx] if idx < len(ids) else "",
                            "scene": meta.get("scene", ""),
                            "risk": meta.get("risk", "medium"),
                            "tags": [t for t in str(meta.get("tags", "")).split(",") if t],
                            "counter": _extract_field(doc, "反制策略"),
                            "scammer": _extract_field(doc, "骗子话术"),
                            "score": round(1.0 - float(distances[idx]), 4) if idx < len(distances) else None,
                        }
                    )
                if out:
                    return out
            except Exception as exc:  # 查询失败退回词法
                self._error = "{}: {}".format(type(exc).__name__, exc)

        return self._lexical_search(query, top_k)

    def _lexical_search(self, query: str, top_k: int) -> List[Dict]:
        q_grams = set(_bigrams(query))
        scored = []
        for item in KNOWLEDGE:
            grams = set(_bigrams(_doc_text(item)))
            overlap = len(q_grams & grams)
            if overlap:
                scored.append((overlap / (len(q_grams) or 1), item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            {
                "id": item["id"],
                "scene": item["scene"],
                "risk": item["risk"],
                "tags": [t for t in item["tags"].split(",") if t],
                "counter": item["counter"],
                "scammer": item["scammer"],
                "score": round(float(score), 4),
            }
            for score, item in scored[: max(1, top_k)]
        ]

    def stats(self) -> Dict:
        return {
            "backend": self.backend,
            "documents": len(KNOWLEDGE),
            "collection": COLLECTION_NAME,
            "error": self._error,
        }


def _extract_field(doc: str, field: str) -> str:
    for line in str(doc).splitlines():
        if line.startswith(field + "："):
            return line.split("：", 1)[1]
    return ""


@lru_cache(maxsize=1)
def get_store() -> RagStore:
    """进程内单例：首次调用时构建内存集合。"""
    return RagStore()


def retrieve(query: str, top_k: int = 3) -> List[Dict]:
    """对外便捷函数。"""
    return get_store().search(query, top_k=top_k)
