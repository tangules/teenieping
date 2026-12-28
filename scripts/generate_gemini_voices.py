#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gemini TTS (gemini-2.5-flash-preview-tts / Kore) 묶음 생성 + 무음 자동 분할 스크립트
- 무료 API 호출 한도를 아끼기 위해 여러 항목을 한 번에 생성한 뒤 무음 구간으로 정확히 분할합니다.
- 이미 Gemini로 생성한 파일은 scripts/.gemini_voice_done.json 에 기록하여,
  한도에 걸려 중단되어도 다음 날 실행하면 남은 항목부터 자동으로 이어서 생성합니다.
"""

import os
import sys
import json
import time
import array
import argparse
import lameenc
from google import genai
from google.genai import types

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_JS = os.path.join(BASE_DIR, "data", "teenieping-data.js")
AUDIO_DIR = os.path.join(BASE_DIR, "audio")
MANIFEST_PATH = os.path.join(BASE_DIR, "scripts", ".gemini_voice_done.json")

MODEL = "gemini-2.5-flash-preview-tts"
VOICE = "Kore"
SAMPLE_RATE = 24000

CHO = ['ㄱ','ㄲ','ㄴ','ㄷ','ㄸ','ㄹ','ㅁ','ㅂ','ㅃ','ㅅ','ㅆ','ㅇ','ㅈ','ㅉ','ㅊ','ㅋ','ㅌ','ㅍ','ㅎ']
JUNG = ['ㅏ','ㅐ','ㅑ','ㅒ','ㅓ','ㅔ','ㅕ','ㅖ','ㅗ','ㅘ','ㅙ','ㅚ','ㅛ','ㅜ','ㅝ','ㅞ','ㅟ','ㅠ','ㅡ','ㅢ','ㅣ']

JAMO_NAMES = {
    "ㄱ": "기역", "ㄲ": "쌍기역", "ㄴ": "니은", "ㄷ": "디귿", "ㄸ": "쌍디귿", "ㄹ": "리을",
    "ㅁ": "미음", "ㅂ": "비읍", "ㅃ": "쌍비읍", "ㅅ": "시옷", "ㅆ": "쌍시옷", "ㅇ": "이응",
    "ㅈ": "지읒", "ㅉ": "쌍지읒", "ㅊ": "치읓", "ㅋ": "키읔", "ㅌ": "티읕", "ㅍ": "피읖", "ㅎ": "히읗",
    "ㅏ": "아", "ㅐ": "애", "ㅑ": "야", "ㅒ": "얘", "ㅓ": "어", "ㅔ": "에", "ㅕ": "여", "ㅖ": "예",
    "ㅗ": "오", "ㅘ": "와", "ㅙ": "왜", "ㅚ": "외", "ㅛ": "요", "ㅜ": "우", "ㅝ": "워", "ㅞ": "웨",
    "ㅟ": "위", "ㅠ": "유", "ㅡ": "으", "ㅢ": "의", "ㅣ": "이",
}


def load_api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        env_path = os.path.join(BASE_DIR, ".env")
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip().startswith("GEMINI_API_KEY="):
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")
                        break
    if not key:
        raise RuntimeError("GEMINI_API_KEY 환경변수가 설정되어 있지 않습니다.")
    return key


def load_teenieping_data() -> list:
    with open(DATA_JS, "r", encoding="utf-8") as f:
        text = f.read()
    start, end = text.index("["), text.rindex("]")
    return json.loads(text[start:end + 1])


def load_manifest() -> set:
    if os.path.exists(MANIFEST_PATH):
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            pass
    return set()


def save_manifest(done: set):
    os.makedirs(os.path.dirname(MANIFEST_PATH), exist_ok=True)
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(sorted(done), f, ensure_ascii=False, indent=2)


def encode_mp3_bytes(pcm_bytes: bytes) -> bytes:
    enc = lameenc.Encoder()
    enc.set_bit_rate(64)
    enc.set_in_sample_rate(SAMPLE_RATE)
    enc.set_channels(1)
    enc.set_quality(2)
    return enc.encode(pcm_bytes) + enc.flush()


def encode_mp3(pcm_bytes: bytes, out_path: str):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    mp3_data = encode_mp3_bytes(pcm_bytes)
    with open(out_path, "wb") as f:
        f.write(mp3_data)


def _norm_ko(s: str) -> str:
    # 한국어 발음 동음/유사음 정규화 (ASR 표기 미세 차이 허용, 밀림/다른 글자는 확실히 거부)
    s = "".join(c for c in s if c.isalnum())
    for a, b in [
        ("에", "애"), ("예", "얘"), ("웨", "왜"), ("외", "왜"), ("께", "깨"), ("세", "새"),
        ("메", "매"), ("멜", "맬"), ("센", "샌"), ("네", "내"), ("레", "래"), ("베", "배"),
        ("케", "캐"), ("삥", "핑"), ("빙", "핑"),
    ]:
        s = s.replace(a, b)
    return s


def _loose_ko_syllable(ch: str) -> str:
    """초성 평음/경음/격음(ㅂ/ㅃ/ㅍ, ㄱ/ㄲ/ㅋ 등)만 하나로 묶어 ASR 오인식(뽀뽀핑→포포핑)을 구분"""
    code = ord(ch) - 0xAC00
    if code < 0 or code >= 11172:
        return ch
    cho = CHO[code // 588]
    jung = JUNG[(code % 588) // 28]
    cho_map = {
        "ㄲ": "ㄱ", "ㅋ": "ㄱ", "ㄸ": "ㄷ", "ㅌ": "ㄷ",
        "ㅃ": "ㅂ", "ㅍ": "ㅂ", "ㅆ": "ㅅ", "ㅉ": "ㅈ", "ㅊ": "ㅈ",
    }
    jung_map = {
        "ㅔ": "ㅐ", "ㅖ": "ㅒ", "ㅙ": "ㅚ", "ㅞ": "ㅚ",
        "ㅛ": "ㅗ", "ㅠ": "ㅜ", "ㅡ": "ㅜ",
    }
    return cho_map.get(cho, cho) + jung_map.get(jung, jung)


def _loose_ko(s: str) -> str:
    return "".join(_loose_ko_syllable(c) for c in _norm_ko(s))


def verify_clips_blind(client, cat: str, items, clips) -> list[bool]:
    """
    분할된 각 클립을 파일명 없이 gemini-3.5-flash-lite에 들려주어
    실제 발음이 기대 텍스트와 일치하는지 자동 검증합니다 (TTS 한도 소모 없음).
    """
    n = len(clips)
    # 1차: 길이 상한 체크 (프롬프트 문장을 읽어버린 비정상 클립 즉시 차단)
    max_sec = {"chars": 1.8, "jamo": 2.2, "names": 2.8, "correct": 4.5, "prompts": 3.5, "hints": 16.0, "common": 6.5}.get(cat, 10.0)
    ok_flags = [(len(c) / (SAMPLE_RATE * 2)) <= max_sec for c in clips]

    if cat == "hints":
        # 힌트는 길이 검증(3.5s ~ 16s)만으로 충분
        return ok_flags

    mp3_list = [encode_mp3_bytes(c) for c in clips]
    parts = [
        f"아래 한국어 음성 클립 {n}개 각각에서 실제로 들리는 글자나 말을 번호별로 한 줄에 하나씩 그대로 받아적어줘 (형식: 1: 마). 다른 설명 금지:\n"
    ]
    for k, mp3 in enumerate(mp3_list, 1):
        parts.append(f"{k}:")
        parts.append(types.Part.from_bytes(data=mp3, mime_type="audio/mp3"))

    try:
        # 검증은 v1 기본 클라이언트 사용
        vclient = genai.Client(api_key=load_api_key())
        resp = vclient.models.generate_content(model="gemini-3.5-flash-lite", contents=parts)
        parsed = {}
        for ln in (resp.text or "").strip().splitlines():
            if ":" in ln:
                l, r = ln.split(":", 1)
                num = "".join(c for c in l if c.isdigit())
                if num:
                    parsed[int(num)] = r.strip().strip(".!?\"' ")

        for k, ((_, expected_text), clip) in enumerate(zip(items, clips), 1):
            if not ok_flags[k - 1]:
                print(f"    [길이 초과 거부] '{expected_text}' ({len(clip)/(SAMPLE_RATE*2):.2f}s)")
                continue
            heard = parsed.get(k, "")
            # 프롬프트 문장 혼입 차단
            if any(bad_w in heard for bad_w in ["읽어", "선생님", "항목", "목소리", "캐릭터"]):
                ok_flags[k - 1] = False
                print(f"    [안내문 혼입 거부] '{expected_text}' -> '{heard}'")
                continue
            exp_n = _norm_ko(expected_text)
            got_n = _norm_ko(heard)
            if cat in ("names", "correct", "prompts"):
                # 앞 2글자(핵심 이름)가 일반 또는 유사 초성/모음 기준으로 맞으면 통과 (밀림 시 완전히 다른 이름이므로 100% 차단)
                core = exp_n[:2]
                matched = (core in got_n) or (exp_n in got_n) or (_loose_ko(core) in _loose_ko(got_n))
            elif cat == "jamo":
                # 자음/모음은 첫 글자(초성 이름)가 맞으면 통과 (기역/기억, 키읔/키윽 등)
                matched = bool(got_n) and (exp_n[0] == got_n[0] or exp_n in got_n)
            else:
                # chars: 1글자는 정확히 일치하거나 동음 정규화 일치해야 통과
                matched = (got_n == exp_n)
            if not matched:
                ok_flags[k - 1] = False
                print(f"    [검증 불일치 거부] 기대='{expected_text}' | 들림='{heard}'")
    except Exception as e:
        print(f"    [자동 검증 일시 오류 - 길이 기준만 적용]: {str(e)[:120]}")

    return ok_flags


def interleave_items(items: list) -> list:
    """비슷한 소리(로,롤,롯,롱 / 뽀니,뽀득,뽀뽀)가 연속 배치돼 혀 꼬임/반복이 나는 것을 막기 위해 골고루 섞습니다."""
    n = len(items)
    if n <= 4:
        return items
    step = max(2, n // 4)
    out = []
    used = set()
    for start in range(step):
        for idx in range(start, n, step):
            if idx not in used:
                used.add(idx)
                out.append(items[idx])
    return out


def _dp_partition_islands(islands, weights, min_gap_frames: int, min_dur_ms: int):
    """
    텍스트 길이 비율(weights)과 무음 간격을 함께 고려해 K개 발화 구간을 정확히 n개로 최적 분할합니다.
    (힌트처럼 문장 내부에도 쉼표/느낌표 쉼이 있는 경우, 내부 쉼을 경계로 오인하는 문제를 방지)
    """
    k = len(islands)
    n = len(weights)
    if k < n:
        return None

    total_w = sum(weights)
    total_speech = sum(ed - st for st, ed in islands)
    if total_w <= 0 or total_speech <= 0:
        return None

    # 누적 발화 길이 (프레임 단위)
    pref_speech = [0] * (k + 1)
    for idx, (st, ed) in enumerate(islands):
        pref_speech[idx + 1] = pref_speech[idx] + (ed - st)

    min_dur_frames = min_dur_ms / 10.0
    NEG_INF = -1e18

    # dp[i][j] = 앞 i개 항목에 islands[0..j-1]을 배정했을 때 최대 점수
    dp = [[NEG_INF] * (k + 1) for _ in range(n + 1)]
    parent = [[-1] * (k + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0

    for i in range(1, n + 1):
        expected_speech = total_speech * (weights[i - 1] / total_w)
        lo_speech = expected_speech * 0.48
        hi_speech = expected_speech * 1.75

        for j in range(i, k - (n - i) + 1):
            best_val = NEG_INF
            best_p = -1
            for p in range(i - 1, j):
                if dp[i - 1][p] <= NEG_INF / 2:
                    continue
                # 이전 그룹과의 경계 무음 간격 검사 (i > 1일 때)
                gap_bonus = 0.0
                if i > 1:
                    gap = islands[p][0] - islands[p - 1][1]
                    if gap < min_gap_frames:
                        continue
                    gap_bonus = min(gap, 250) * 0.025  # 긴 무음 경계에 높은 가산점

                seg_span = islands[j - 1][1] - islands[p][0]
                if seg_span < min_dur_frames:
                    continue

                seg_speech = pref_speech[j] - pref_speech[p]
                if seg_speech < lo_speech or seg_speech > hi_speech:
                    continue

                len_penalty = abs(seg_speech - expected_speech) / max(expected_speech, 1.0)
                score = dp[i - 1][p] + gap_bonus - len_penalty * 2.0
                if score > best_val:
                    best_val = score
                    best_p = p

            dp[i][j] = best_val
            parent[i][j] = best_p

    if dp[n][k] <= NEG_INF / 2:
        return None

    # 역추적으로 n개 그룹 복원
    groups = []
    cur = k
    for i in range(n, 0, -1):
        prev = parent[i][cur]
        groups.append([islands[prev][0], islands[cur - 1][1]])
        cur = prev
    groups.reverse()
    return groups


def _try_split_energies(energies, num_frames: int, n: int, thresh: float, min_inter_gap_ms: int, micro_gap_frames: int, min_dur_ms: int = 120, weights=None):
    active = [e > thresh for e in energies]

    islands = []
    i = 0
    while i < num_frames:
        if active[i]:
            start = i
            while i < num_frames and active[i]:
                i += 1
            if i - start >= 3:
                islands.append([start, i])
        else:
            i += 1

    if len(islands) < n:
        return None

    merged = [islands[0]]
    for seg in islands[1:]:
        if seg[0] - merged[-1][1] <= micro_gap_frames:
            merged[-1][1] = seg[1]
        else:
            merged.append(seg)
    islands = merged

    if len(islands) < n:
        return None

    min_gap_frames = min_inter_gap_ms // 10

    # 텍스트 길이 가중치가 주어지면 DP 기반 최적 분할 우선 사용 (문장 내 쉼표/느낌표 오분할 방지)
    if weights is not None and len(weights) == n:
        return _dp_partition_islands(islands, weights, min_gap_frames, min_dur_ms)

    while len(islands) > n:
        min_gap = 10**9
        min_idx = 0
        for idx in range(len(islands) - 1):
            gap = islands[idx + 1][0] - islands[idx][1]
            if gap < min_gap:
                min_gap = gap
                min_idx = idx
        islands[min_idx][1] = islands[min_idx + 1][1]
        del islands[min_idx + 1]

    for idx in range(len(islands) - 1):
        if islands[idx + 1][0] - islands[idx][1] < min_gap_frames:
            return None

    durs = [(seg[1] - seg[0]) * 10 for seg in islands]
    if min(durs) < min_dur_ms:
        return None

    # 잡음 1조각이 독립 구간으로 잘못 잡히는 것 방지 (중앙값 대비 지나치게 짧은 구간 거부)
    if n >= 3:
        sorted_durs = sorted(durs)
        median_dur = sorted_durs[n // 2]
        if min(durs) < median_dur * 0.32:
            return None

    return islands


def split_pcm_into_n(pcm_bytes: bytes, n: int, min_inter_gap_ms: int = 260, pad_ms: int = 70, min_dur_ms: int = 120, texts=None):
    """
    24kHz 16-bit mono PCM에서 다중 임계값/무음 간격을 자동 탐색해 정확히 n개 구간으로 분할합니다.
    - 엄격한 기준부터 점진적으로 완화하며 탐색해, 이미 받아온 음성을 버리지 않고 최대한 살립니다.
    """
    samples = array.array("h")
    samples.frombytes(pcm_bytes)
    total = len(samples)
    if total == 0:
        return None

    frame_len = SAMPLE_RATE // 100  # 240 samples = 10ms
    num_frames = total // frame_len
    energies = []
    for i in range(num_frames):
        s = i * frame_len
        chunk = samples[s:s + frame_len]
        energies.append(sum(abs(x) for x in chunk) / frame_len)

    peak = max(energies) if energies else 0
    if peak < 200:
        return None

    # 텍스트 길이 기반 기대 발화 비율 (공백/기호 제외한 실글자 수 기준)
    weights = None
    if texts is not None and len(texts) == n:
        weights = [max(1, sum(1 for c in t if c.isalnum())) for t in texts]

    islands = None
    # 엄격한 기준 -> 유연한 기준 순서로 자동 탐색 (추가 API 호출 0회)
    for gap_ms in [min_inter_gap_ms, 200, 150]:
        for ratio in [0.035, 0.05, 0.025, 0.07, 0.09, 0.018]:
            thresh = max(140.0, peak * ratio)
            micro_frames = 12 if gap_ms >= 200 else 8
            cand = _try_split_energies(
                energies, num_frames, n, thresh, gap_ms, micro_frames,
                min_dur_ms=min_dur_ms, weights=weights
            )
            if cand is not None:
                islands = cand
                break
        if islands is not None:
            break

    if islands is None:
        return None

    # 앞뒤 여백(pad_ms)을 자연스럽게 포함하되 이웃 구간과 겹치지 않도록 자름
    pad_frames = pad_ms // 10
    clips = []
    for idx, (st, ed) in enumerate(islands):
        left_bound = 0 if idx == 0 else (islands[idx - 1][1] + st) // 2
        right_bound = num_frames if idx == len(islands) - 1 else (ed + islands[idx + 1][0]) // 2
        s_frame = max(left_bound, st - pad_frames)
        e_frame = min(right_bound, ed + pad_frames)
        start_byte = s_frame * frame_len * 2
        end_byte = e_frame * frame_len * 2
        clips.append(pcm_bytes[start_byte:end_byte])

    return clips


def build_all_tasks():
    """우선순위 순으로 생성할 음성 목록을 반환합니다: [(category, rel_path, spoken_text), ...]"""
    data = load_teenieping_data()
    names = sorted({d["name"] for d in data})
    chars = sorted({ch for n in names for ch in n if ch.strip()})

    tasks = []

    # 1. 공통 축하/안내 멘트 (가장 먼저 업그레이드)
    tasks.append(("common", "common/catch.mp3", "와! 한 번에 맞혔어요! 티니핑 캐치!"))
    tasks.append(("common", "common/almost.mp3", "잘했어요! 다음엔 한 번에 캐치해 보자!"))
    tasks.append(("common", "common/finish.mp3", "우와! 문제를 모두 풀었어요! 정말 잘했어요, 츄!"))
    tasks.append(("common", "common/tts_on.mp3", "하츄핑 목소리가 켜졌어요, 츄!"))

    # 2. 자모 40개 (2단계에서 매우 자주 재생)
    for jamo, spoken in JAMO_NAMES.items():
        tasks.append(("jamo", f"jamo/{jamo}.mp3", spoken))

    # 3. 캐릭터 이름 154개 (1단계·도감·결과 화면)
    for name in names:
        tasks.append(("names", f"names/{name}.mp3", name))

    # 4. 낱글자 음절 186개 (2단계 글자 완성 시)
    for ch in chars:
        tasks.append(("chars", f"chars/{ch}.mp3", ch))

    # 5. 정답 축하 154개
    for name in names:
        tasks.append(("correct", f"correct/{name}.mp3", f"{name}! 정답이에요!"))

    # 6. 문제 안내 154개 (정답듣기 버튼)
    for name in names:
        tasks.append(("prompts", f"prompts/{name}.mp3", f"{name}을 찾아봐!"))

    # 7. 힌트 154개
    for item in data:
        name = item["name"]
        kw = item["keyword"].replace("/", ", ").replace("·", ", ")
        desc = item["desc"].replace("/", ", ").replace("·", ", ")
        tasks.append(("hints", f"hints/{name}.mp3", f"힌트! {kw}의 티니핑이에요! {desc}"))

    return tasks


BATCH_SIZES = {
    "common": 4,
    "jamo": 4,
    "names": 6,
    "chars": 6,
    "correct": 5,
    "prompts": 8,
    "hints": 3,
}

STYLE_BY_CAT = {
    "common": "Say cheerfully and warmly in Korean:",
    "jamo": "한국어 자음 모음 발음:",
    "names": "Say cheerfully and clearly in a warm Korean teacher voice:",
    "chars": "한국어 낱글자 발음:",
    "correct": "Say brightly and cheerfully in Korean:",
    "prompts": "Say warmly and playfully in Korean:",
    "hints": "Say warmly and clearly in Korean:",
}


def call_gemini_tts(client, cat: str, texts: list[str]) -> bytes:
    # Gemini TTS 공식 권장 최소 프롬프트: 복잡한 금지 규칙 대신 짧은 영어 톤 지시 + 콜론 + 대사만 전달
    style = STYLE_BY_CAT[cat]
    if len(texts) == 1:
        prompt = f"{style}\n{texts[0]}"
    else:
        joined = "\n\n...\n\n".join(texts)
        prompt = f"{style}\n\n{joined}"

    resp = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE)
                )
            ),
        ),
    )
    if (
        not resp.candidates
        or not resp.candidates[0].content
        or not resp.candidates[0].content.parts
        or not resp.candidates[0].content.parts[0].inline_data
    ):
        reason = getattr(resp.candidates[0], "finish_reason", "UNKNOWN") if resp.candidates else "NO_CANDIDATES"
        raise ValueError(f"Empty audio response (finish_reason={reason})")
    return resp.candidates[0].content.parts[0].inline_data.data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--category", type=str, default=None, help="특정 카테고리만 생성 (common, jamo, names, chars, correct, prompts, hints)")
    parser.add_argument("--max-calls", type=int, default=999, help="이번 실행에서 최대 API 호출 수")
    parser.add_argument("--delay", type=float, default=22.0, help="무료 API RPM(분당 3회) 준수를 위한 호출 간 대기 초")
    args = parser.parse_args()

    client = genai.Client(api_key=load_api_key(), http_options={"api_version": "v1beta", "timeout": 120000})
    done = load_manifest()
    all_tasks = build_all_tasks()

    # 같은 대사를 공유하는 파일(예: 6기 일반 프린세스핑 15종 힌트)은 1번만 생성해서 복사
    pending = [t for t in all_tasks if t[1] not in done and (args.category is None or t[0] == args.category)]

    # 이미 완료된 파일과 대사가 완전히 동일한 미완료 파일은 API 호출 없이 바로 복사
    done_text_to_rel = {txt: rel for _, rel, txt in all_tasks if rel in done}
    reused = 0
    still_pending = []
    for cat, rel, txt in pending:
        if txt in done_text_to_rel:
            src_path = os.path.join(AUDIO_DIR, done_text_to_rel[txt])
            dst_path = os.path.join(AUDIO_DIR, rel)
            if os.path.exists(src_path):
                with open(src_path, "rb") as sf, open(dst_path, "wb") as df:
                    df.write(sf.read())
                done.add(rel)
                reused += 1
                continue
        still_pending.append((cat, rel, txt))
    if reused:
        save_manifest(done)
        print(f"동일 대사 {reused}개 파일은 기존 Gemini 음성 복사로 즉시 완료!")
    pending = still_pending

    print(f"전체 {len(all_tasks)}개 중 완료 {len(done)}개, 남은 작업 {len(pending)}개")
    if not pending:
        print("모든 음성이 이미 Gemini TTS로 생성되어 있습니다!")
        return

    # 카테고리별로 묶기 (같은 대사가 여러 파일이면 대표 1개만 호출하고 나머지는 복사 목록에 묶음)
    batches = []
    by_cat = {}
    for cat, rel, txt in pending:
        cat_map = by_cat.setdefault(cat, {})
        cat_map.setdefault(txt, []).append(rel)

    for cat in ["common", "names", "correct", "hints", "chars", "jamo", "prompts"]:
        cat_map = by_cat.get(cat, {})
        items = [(rels, txt) for txt, rels in cat_map.items()]
        if cat in ("chars", "names"):
            items = interleave_items(items)
        bs = BATCH_SIZES[cat]
        for i in range(0, len(items), bs):
            batches.append((cat, items[i:i + bs]))

    print(f"총 {len(batches)}개 묶음(API 호출)으로 처리 예정 (최대 호출 제한: {args.max_calls})")

    calls_made = 0
    saved_files = 0
    idx = 0

    while idx < len(batches) and calls_made < args.max_calls:
        cat, items = batches[idx]
        texts = [t for _, t in items]
        print(f"\n[{calls_made + 1}] {cat} 묶음 ({len(items)}개): {texts[0]} ~ {texts[-1]}")

        try:
            pcm = call_gemini_tts(client, cat, texts)
            calls_made += 1
        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                print(f"  [한도 도달] 429 응답: {err_str[:220]}")
                # 일일 한도(PerDay)인지 분당 한도(PerMinute)인지 확인
                if "PerDay" in err_str or "daily" in err_str.lower() or "GenerateRequestsPerDay" in err_str:
                    print("  -> 무료 API 일일 한도에 도달하여 여기서 안전하게 중단합니다. (내일 다시 실행하면 이어서 진행됩니다)")
                    break
                print("  -> 분당 한도 초과 가능성, 62초 대기 후 1회 재시도...")
                time.sleep(62)
                try:
                    pcm = call_gemini_tts(client, cat, texts)
                    calls_made += 1
                except Exception as e2:
                    print(f"  -> 재시도도 한도 초과: {str(e2)[:200]}\n  -> 안전하게 중단합니다.")
                    break
            else:
                print(f"  [오류] {type(e).__name__}: {err_str[:220]}")
                idx += 1
                time.sleep(args.delay)
                continue

        if len(items) == 1:
            clips = [pcm]
        else:
            min_dur = 3500 if cat == "hints" else 120
            clips = split_pcm_into_n(pcm, len(items), min_inter_gap_ms=260, min_dur_ms=min_dur, texts=texts)

        if clips is None:
            print(f"  [분할 검증 실패] {len(items)}개 구간을 정확히 분리하지 못했습니다.")
            if len(items) > 4:
                mid = len(items) // 2
                print(f"  -> 안전을 위해 {mid}개 + {len(items) - mid}개로 반씩 나눠 재시도합니다.")
                batches[idx:idx + 1] = [(cat, items[:mid]), (cat, items[mid:])]
            else:
                print(f"  -> 소규모 묶음 실패로 건너뜁니다.")
                idx += 1
        else:
            durs = [len(c) / (SAMPLE_RATE * 2) for c in clips]
            ok_flags = verify_clips_blind(client, cat, items, clips)
            batch_saved = 0
            for (rels, _), clip_pcm, is_ok in zip(items, clips, ok_flags):
                if not is_ok:
                    continue
                for rel in rels:
                    out_path = os.path.join(AUDIO_DIR, rel)
                    encode_mp3(clip_pcm, out_path)
                    done.add(rel)
                    saved_files += 1
                    batch_saved += 1
            save_manifest(done)
            print(f"  [검증 완료] {batch_saved}/{sum(len(r) for r, _ in items)}개 검증 통과·저장! (길이 {min(durs):.2f}s ~ {max(durs):.2f}s, 누적 {len(done)}/{len(all_tasks)})")
            idx += 1

        if idx < len(batches) and calls_made < args.max_calls:
            time.sleep(args.delay)

    print(f"\n=== 완료 요약 ===")
    print(f"이번 실행: API 호출 {calls_made}회, MP3 {saved_files}개 생성")
    print(f"전체 누적: {len(done)} / {len(all_tasks)}개 완료")


if __name__ == "__main__":
    main()
