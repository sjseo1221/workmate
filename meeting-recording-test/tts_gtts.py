"""
텍스트 → 음성(MP3) 변환 스크립트 (gTTS: Google Text-to-Speech)

설치:
    pip install gTTS

실행 예:
    python tts_gtts.py                          # 기본 회의 스크립트를 meeting.mp3로 저장
    python tts_gtts.py -t "안녕하세요" -o hi.mp3   # 직접 입력한 텍스트 변환
    python tts_gtts.py -f script.txt -o out.mp3   # 텍스트 파일 변환
    python tts_gtts.py --slow                     # 느린 속도로 읽기
"""

import argparse
import os
import sys

from gtts import gTTS
from gtts.tts import gTTSError

DEFAULT_TEXT = """
김PD: 자, 시작할게요. 다음 달 5일 겨울 업데이트 관련해서 진행 상황부터 공유해 주세요.
박기획: 네, 신규 캐릭터 서리 마법사 기획은 끝났고요, 겨울 이벤트 던전 보상 테이블도 어제 확정했습니다.
이개발: 개발은 80% 정도 진행됐습니다. 그런데 신규 던전 보스 패턴에서 프레임 드랍이 좀 있어서, 이번 주 안에 최적화하겠습니다.
김PD: 저사양 기기에서 특히 심한가요?
이개발: 네, 안드로이드 구형 기기에서 30프레임 밑으로 떨어집니다. 이펙트 수를 줄이는 방향으로 보고 있어요.
최QA: QA 쪽에서는 다음 주 월요일부터 테스트 들어가려고 합니다. 최적화 빌드는 금요일까지 받을 수 있을까요?
이개발: 금요일 오후까지 드리겠습니다.
김PD: 좋습니다. 그럼 정리할게요. 기획은 완료됐고, 개발팀은 금요일까지 최적화 빌드를 넘기고, QA는 월요일부터 테스트 시작합니다. 일정이 밀리면 바로 공유해 주세요. 이상입니다, 수고하셨습니다!
""".strip()


def text_to_speech(text: str, output_path: str, lang: str = "ko", slow: bool = False) -> str:
    """텍스트를 MP3 파일로 변환하고 저장 경로를 반환."""
    if not text.strip():
        raise ValueError("변환할 텍스트가 비어 있습니다.")

    tts = gTTS(text=text, lang=lang, slow=slow)
    tts.save(output_path)
    return os.path.abspath(output_path)


def play_audio(path: str) -> None:
    """OS 기본 플레이어로 재생 (Windows / macOS / Linux)."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        os.system(f'open "{path}"')
    else:
        os.system(f'xdg-open "{path}"')


def main() -> None:
    parser = argparse.ArgumentParser(description="gTTS 텍스트 음성 변환기")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("-t", "--text", help="변환할 텍스트")
    group.add_argument("-f", "--file", help="변환할 텍스트 파일 경로 (UTF-8)")
    parser.add_argument("-o", "--output", default="meeting.mp3", help="출력 MP3 파일명")
    parser.add_argument("-l", "--lang", default="ko", help="언어 코드 (ko, en, ja 등)")
    parser.add_argument("--slow", action="store_true", help="느린 속도로 읽기")
    parser.add_argument("--play", action="store_true", help="변환 후 바로 재생")
    args = parser.parse_args()

    if args.text:
        text = args.text
    elif args.file:
        with open(args.file, encoding="utf-8") as f:
            text = f.read()
    else:
        text = DEFAULT_TEXT

    try:
        saved = text_to_speech(text, args.output, lang=args.lang, slow=args.slow)
    except gTTSError as e:
        print(f"[오류] Google TTS 요청 실패 (인터넷 연결 확인): {e}")
        sys.exit(1)
    except (ValueError, OSError) as e:
        print(f"[오류] {e}")
        sys.exit(1)

    print(f"[완료] 음성 파일 저장: {saved}")

    if args.play:
        play_audio(saved)


if __name__ == "__main__":
    main()