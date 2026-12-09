"""CLI entry point for BootloaderMod (supports both desktop GUI and direct CLI commands)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from . import __app_name__, __version__
from .abl import verify_abl_proinfo_mechanism
from .backup import list_backup_sessions
from .config import check_required_files, get_app_root, load_config
from .device import AdbFastbootClient
from .gpt import patch_lun0_gpt_for_proinfo
from .logger import SingleFileRunLogger
from .server import launch_ui
from .workflows import BootloaderWorkflows


def _print_log(msg: str) -> None:
    print(msg, flush=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="BootloaderMod",
        description=f"{__app_name__} v{__version__} - Lenovo TB371FC Unlock & Lock Tool",
    )
    p.add_argument("--dry-run", action="store_true", help="실제 기기 쓰기 없이 시뮬레이션 실행")
    p.add_argument("--port", type=int, default=0, help="웹 UI 서버 포트 (기본: 자동 8765)")
    p.add_argument("--no-browser", action="store_true", help="웹 UI 실행 시 브라우저 자동 열기 끄기")

    sub = p.add_subparsers(dest="command")

    sub.add_parser("ui", help="BootloaderMod 네이티브 데스크톱 창 실행 (기본 동작)")
    sub.add_parser("web", help="(선택) 로컬 브라우저 기반 웹 UI 서버 실행")
    sub.add_parser("check-files", help="실행 폴더 기준 필수 파일(sn.img, Firehose, ADB 등) 점검")
    sub.add_parser("detect", help="연결된 기기(ADB/Fastboot/EDL 9008) 상태 점검")
    sub.add_parser("sessions", help="저장된 백업 세션 목록 출력")

    s_ub = sub.add_parser("unlock-backup", help="Unlock 1단계: 기기 확인 및 전체 파티션 백업")
    s_ub.add_argument("--edl-port", default="")
    s_ub.add_argument("--slot", choices=["a", "b", ""], default="")
    s_ub.add_argument("--sn-img", default="", help="백업 세션에 함께 보관할 sn.img 경로 (생략 시 실행 폴더 자동 감지)")

    s_ue = sub.add_parser("unlock-execute", help="Unlock 2단계: sn.img로 부트로더 언락 실행")
    s_ue.add_argument("sn_img", nargs="?", default="", help="기기 전용 sn.img 경로 (생략 시 실행 폴더의 sn.img 사용)")
    s_ue.add_argument("--session", default="")

    sub.add_parser("check-stock", help="Lock 준비: 순정 ZUI 상태(veritymode=enforcing) 점검")

    s_rs = sub.add_parser("restore-stock", help="Lock 준비: 순정 ZUI QFIL 펌웨어 EDL 복구 (persist 보존)")
    s_rs.add_argument("firmware_dir", help="압축을 푼 순정 ZUI QFIL 펌웨어 폴더 (또는 image 폴더)")
    s_rs.add_argument("--edl-port", default="")

    s_rp = sub.add_parser("lock-prepare", aliases=["relock-prepare"], help="Lock 1단계: ABL 검증 + 임시 proinfo GPT 적용")
    s_rp.add_argument("--session", default="", help="사용할 백업 세션 디렉터리")
    s_rp.add_argument("--edl-port", default="")
    s_rp.add_argument("--slot", choices=["a", "b", ""], default="")
    s_rp.add_argument("--allow-digest-mismatch", action="store_true")

    sub.add_parser("lock-execute", aliases=["relock-lock"], help="Lock 2단계: fastboot flashing lock 실행")

    s_rr = sub.add_parser("lock-restore", aliases=["relock-restore"], help="Lock 3단계: 원본 LUN 0 GPT 복원")
    s_rr.add_argument("--session", required=True, help="복원할 백업 세션 디렉터리")
    s_rr.add_argument("--edl-port", default="")

    sub.add_parser("verify", help="최종 잠금/Verified Boot 상태 검증")

    s_abl = sub.add_parser("check-abl", help="오프라인 abl.elf proinfo 호환성 검증")
    s_abl.add_argument("abl_file")

    s_gpt = sub.add_parser("patch-gpt", help="오프라인 LUN 0 GPT 패치 (rawdump -> proinfo)")
    s_gpt.add_argument("orig_main")
    s_gpt.add_argument("orig_bak")
    s_gpt.add_argument("out_main")
    s_gpt.add_argument("out_bak")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command in (None, "ui"):
        try:
            from .desktop_ui import launch_desktop_ui
        except ImportError as exc:
            if getattr(sys, "frozen", False):
                print(
                    "[ERROR] 내장된 데스크톱 UI(PySide6/Qt6) 공유 라이브러리를 불러오지 못했습니다.\n"
                    "  원인: 시스템 glibc/Qt 런타임 버전 불일치 또는 필수 시스템 라이브러리 누락\n"
                    "  해결: ./build_linux.sh 로 현재 OS에서 직접 빌드하거나 시스템 라이브러리를 확인해 주세요.\n"
                    f"  상세 오류: {exc}",
                    file=sys.stderr,
                )
            else:
                print(
                    "[ERROR] 데스크톱 UI 모듈(PySide6)이 설치되어 있지 않습니다.\n"
                    "  설치 방법: ./build_linux.sh (또는 pip install PySide6-Essentials)\n"
                    f"  상세 오류: {exc}",
                    file=sys.stderr,
                )
            return 1
        return launch_desktop_ui(dry_run=bool(args.dry_run))

    if args.command == "web":
        return launch_ui(
            port=args.port,
            open_browser=not args.no_browser,
            dry_run=bool(args.dry_run),
        )

    cfg = load_config()
    if args.dry_run:
        cfg.dry_run = True

    try:
        if args.command == "check-files":
            payload = {
                "app_root": str(get_app_root()),
                "backups_dir": cfg.backups_dir,
                "required_files": check_required_files(cfg),
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return 0

        if args.command == "detect":
            snap = AdbFastbootClient(cfg, log=_print_log).probe_device()
            print(json.dumps(dataclasses.asdict(snap), indent=2, ensure_ascii=False))
            return 0

        if args.command == "sessions":
            print(
                json.dumps(
                    list_backup_sessions(Path(cfg.backups_dir)), indent=2, ensure_ascii=False
                )
            )
            return 0

        if args.command == "check-abl":
            res = verify_abl_proinfo_mechanism(Path(args.abl_file))
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        if args.command == "patch-gpt":
            res = patch_lun0_gpt_for_proinfo(
                Path(args.orig_main),
                Path(args.orig_bak),
                Path(args.out_main),
                Path(args.out_bak),
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        run_log = SingleFileRunLogger()
        run_log.start_run(args.command, dry_run=cfg.dry_run)

        def _cli_log(msg: str) -> None:
            run_log.write(msg)
            _print_log(msg)

        try:
            wf = BootloaderWorkflows(cfg, log=_cli_log)
            if args.command == "unlock-backup":
                res = wf.unlock_backup(
                    port_override=args.edl_port,
                    slot_override=args.slot,
                    sn_img_path=args.sn_img,
                )
            elif args.command == "unlock-execute":
                res = wf.unlock_execute(sn_img_path=args.sn_img, session_dir=args.session)
            elif args.command == "check-stock":
                res = wf.check_stock_status()
            elif args.command == "restore-stock":
                res = wf.restore_stock_firmware(
                    firmware_dir=args.firmware_dir,
                    port_override=args.edl_port,
                )
            elif args.command in ("lock-prepare", "relock-prepare"):
                res = wf.relock_prepare(
                    session_dir=args.session,
                    port_override=args.edl_port,
                    slot_override=args.slot,
                    allow_digest_mismatch=args.allow_digest_mismatch,
                )
            elif args.command in ("lock-execute", "relock-lock"):
                res = wf.relock_lock()
            elif args.command in ("lock-restore", "relock-restore"):
                res = wf.relock_restore(session_dir=args.session, port_override=args.edl_port)
            elif args.command == "verify":
                res = wf.verify_device()
            else:
                parser.print_help()
                run_log.finish(False, "unknown command")
                return 2
            run_log.finish(True, json.dumps(res, ensure_ascii=False))
        except Exception as exc:
            run_log.write(f"[ERROR] {exc}")
            run_log.finish(False, str(exc))
            raise

        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
