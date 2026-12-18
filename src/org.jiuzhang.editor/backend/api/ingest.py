"""拖入文件的入库通道：把老师拖进来的文件变成中转站里的一批待审题。

写通道与中转站同权：必须带一次性写令牌（AGENTS §5）。
插件走宿主转发（``ingest.files``），宿主自己拖进来的文件走这条 HTTP 口子，
两条路最终落进同一个 ``pending.service``，口径只有一处。

**两段式**：响应先把批次立起来（Word / 文本类放一条「正在解析」占位题，
PDF 只立空批次），识别、页图渲染与 OCR 在响应之后的后台任务里跑完。
老师粘贴一张截图不必盯着屏幕等模型转写。
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException

from ..ingest import adaptive
from ..ingest import parallel
from ..ingest import service as ingest
from ..pending import service
from ..questions import store as questions
from ..ingest.layout import router as layout_router
from ..ingest.recognize import router as recognize_router
from jzo_plugin_sdk.security import require_write_token

router = APIRouter(tags=["ingest"])

logger = logging.getLogger(__name__)

# 解析重活（页图渲染 / OCR / 裁图）一律进工作线程池：事件循环只负责回包，
# 老师点「开始解析」后 /healthz 与批次轮询不再被堵成假卡死。
# 线程池按最大档 8 常开，真正同时跑几个由 ParseGate 现算：默认 1（旧行为不变），
# 前端每次请求带 parse_workers（只认 1/2/4/8）；本地引擎同样认档，引擎内部
# 由 local_guard 串行化不可重入的共享实例。系统持续过载时 AdaptiveMonitor
# 只下调运行时有效档，不改用户偏好。
# 整块下架＝恢复直接 add_task(run_ingest_jobs)。
_JOB_POOL = ThreadPoolExecutor(max_workers=max(parallel.ALLOWED_WORKERS),
                               thread_name_prefix="jzo-ingest")
_JOB_GATE = parallel.ParseGate(parallel.DEFAULT_WORKERS)
# 运行时有效档（requested/effective 两层）；批次列表接口读同一份状态给前端。
_WORKERS = adaptive.WORKERS
_LOAD_MONITOR = adaptive.AdaptiveMonitor(_JOB_GATE, _WORKERS)


def _apply_globals(staged: dict[str, Any], globals_hint: Any) -> None:
    """把宿主送来的全局设置并进刚立好的批次。

    宿主在本机设置里选了学段 / 学科 / 教材版本，上传时随请求送过来：文件名字面没有
    学科时按它补上（优先级 文件名解析 → 全局设置 → 留空）。兜底失败只记日志，
    绝不拦住已经立好的批次。
    """
    if not isinstance(globals_hint, dict) or not globals_hint:
        return
    from ..pending.meta import autofill_globals

    for one in staged.get("batches") or []:
        batch_id = str((one or {}).get("batch_id") or "")
        try:
            report = autofill_globals.apply_global_defaults(batch_id, globals_hint)
        except Exception:  # noqa: BLE001 - 兜底失败不影响已立好的批次
            logger.exception("全局设置兜底失败：批次 %s", batch_id)
            continue
        if report.get("applied"):
            one["meta_globals"] = report


def _deliver_group(background: BackgroundTasks, group: dict[str, Any],
                   workers: int = parallel.DEFAULT_WORKERS,
                   exclusive: bool = False, load_guard: bool = True) -> bool:
    """把一组作业交给解析池：带着批次身份证交付，不只带一个批次号。

    分组里的 batch_id 与作业自己的 batch_claim.batch_id 必须是同一批；对不上说明
    上游把作业配错了批，宁可不排这一组（日志留痕），也绝不把 A 卷写进 B 批。
    作业进池之后还要在 run_ingest_jobs 开工前、每次落盘前再对一次身份证——
    队列里一排就是几十分钟，期间批次可能被删、号可能被下一批复用。

    ``workers`` / ``exclusive`` 来自本次请求：本地与云端都按同一档位限流；
    引擎内部的共享实例由 ``ingest.local_guard`` 串行化，不再整池独占。
    ``load_guard`` 只对本地重算引擎开启 CPU/内存自适应降档，云端 MinerU 不降。
    """
    batch_id = str((group or {}).get("batch_id") or "")
    jobs = [job for job in ((group or {}).get("jobs") or []) if isinstance(job, dict)]
    if not batch_id or not jobs:
        return False
    for job in jobs:
        claim = job.get(ingest.BATCH_CLAIM_KEY)
        claimed = str(claim.get("batch_id") or "") if isinstance(claim, dict) else ""
        if claimed != batch_id:
            logger.error("[INGEST] 分组批次号 %s 与作业身份证 %s 对不上，这一组不排解析",
                         batch_id, claimed or "（无）")
            return False
    background.add_task(_JOB_POOL.submit, _run_job_guarded, batch_id, jobs,
                        str((group or {}).get("layout_engine") or "auto"),
                        str((group or {}).get("recognize_engine") or "auto"),
                        bool(exclusive), bool(load_guard))
    return True


def _run_job_guarded(batch_id: str, jobs: list[dict[str, Any]],
                     layout_engine: str, recognize_engine: str,
                     exclusive: bool = False, load_guard: bool = True) -> None:
    """闸门内跑一段后台解析：按档位限流；异常也必须放闸。"""
    _JOB_GATE.acquire(exclusive, guard=load_guard)
    try:
        _run_job_sync(batch_id, jobs, layout_engine, recognize_engine)
    finally:
        _JOB_GATE.release(exclusive, guard=load_guard)


def _run_job_sync(batch_id: str, jobs: list[dict[str, Any]],
                  layout_engine: str, recognize_engine: str) -> None:
    """工作线程入口：自开事件循环跑完整段后台解析；异常必须留痕，不许被线程池吞掉。"""
    try:
        asyncio.run(ingest.run_ingest_jobs(batch_id, jobs, layout_engine, recognize_engine))
    except Exception:  # noqa: BLE001 - 单批失败只记日志，不带崩底座
        logger.exception("后台解析失败：批次 %s", batch_id)


@router.post(
    "/api/ingest/files",
    status_code=201,
    summary="拖入的文件 → 中转站新批次",
    dependencies=[Depends(require_write_token)],
)
async def ingest_files(background: BackgroundTasks,
                       payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """请求体形如 ``{"files": [...], "layout_engine": "auto", "recognize_engine": "auto"}``。

    ``layout_engine`` / ``recognize_engine`` 取 ``auto`` 或插件 catalog 声明的引擎 id；
    老插件的 ``cloud`` / ``full_ocr`` / ``channel`` 旧值经 catalog 别名兼容映射。
    ``parse_workers`` 是解析池并发档，只认 1/2/4/8，缺省或越界一律回 1；
    本地引擎同样认档（引擎内部串行化共享实例），系统持续过载时只下调本次
    运行的有效档，不改这里保存的偏好。具体档只走选中的引擎，失败显性化；
    未就绪的残留值归一回 auto 并在批次 note 说明。后端按**后缀**分拣：文本类
    与 Word 走轻量解析，PDF 一律渲染成原卷大图，图片走识别引擎。``.zip`` 静默忽略。

    **一个文件一个批次**：拖 9 份卷子就立 9 个批次（B-002、B-003……），
    各认各的、各解析各的；``batch_id`` 回第一份的批次号，``batch_ids`` / ``batches``
    回完整清单，单文件时与旧口径完全一致。

    文件**类型**认不出（后缀丢了、内容也不是 PDF/Word/图片）时整包拒收，
    在建批前抛 ``IngestError``（400），绝不静默落占位题；类型认得但 OCR /
    切题失败时仍留一条明写「待识别」的占位题，图也挂在那儿，等老师自己补。
    返回体里的 ``warnings`` 是这些如实说明。
    """
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise HTTPException(status_code=400, detail="缺少 files 数组")
    try:
        layout_engine = layout_router.normalize_engine(payload.get("layout_engine"))
        recognize_engine = payload.get("recognize_engine")
        if not recognize_engine and payload.get("channel"):
            recognize_engine = recognize_router.from_legacy_channel(payload.get("channel"))
        recognize_engine = recognize_router.normalize_engine(recognize_engine)
        # 解析池并发：只认 1/2/4/8，缺省/越界回 1；本地引擎同样认档。
        # 档位每次请求现设，改完下一次【开始解析】立刻生效，不用重启宿主。
        # 用户偏好写进 requested；自适应只动 effective，下个请求重新按偏好起算。
        local_engine = parallel.engines_local(layout_engine, recognize_engine)
        load_guard = parallel.needs_load_guard(layout_engine, recognize_engine)
        workers = parallel.workers_for(payload.get("parse_workers"), local=local_engine)
        _WORKERS.set_requested(workers)
        _JOB_GATE.set_limit(_WORKERS.effective)
        staged = ingest.stage_ingest(files, layout_engine=layout_engine,
                                     recognize_engine=recognize_engine,
                                     force=payload.get("force") is True)
        job_groups = staged.pop("jobs", [])
        # 全局设置兜底：文件名里没有学科时用老师选的那一科补上（上传那一刻就落库）。
        _apply_globals(staged, payload.get("globals"))
        # 一个文件一个批次：每批各排各的后台解析，互不拖累；
        # submit 本身瞬间返回，重活在 _JOB_POOL 的工作线程里跑，不占事件循环。
        # 交付的凭据是「批次身份证」而不只是批次号：号会被下一批复用（next_batch_id
        # 取现有最大号 + 1），作业在队列里可能排几十分钟，只认号就会把旧卷写进
        # 新批（2026-12-08 错配事故）。_deliver_group 是交付前的最后一道配对自检。
        delivered = sum(1 for group in job_groups
                        if _deliver_group(background, group, workers, False, load_guard))
        if delivered:
            # 有任务才起负载监控：空闲时不采样、不动作。
            _LOAD_MONITOR.ensure_running()
        staged["parsing"] = delivered > 0
        # parse_workers＝老师偏好（前端刷新后按它显示）；effective 才是当前运行档。
        staged["parse_workers"] = workers
        staged["parse_workers_effective"] = _WORKERS.effective
        staged["parse_workers_note"] = _WORKERS.status().get("note") or ""
        return staged
    except ingest.IngestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except questions.QuestionValidationError as exc:
        raise HTTPException(
            status_code=422, detail={"message": "题目不符合 Schema", "errors": exc.errors}
        ) from exc
    except service.PendingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PendingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
