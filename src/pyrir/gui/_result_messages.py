"""録音品質・I/O遅延測定の診断を結果画面で説明する。保存した判定やコードは変更しない。"""

import re

AUTO_CONNECTION_PREFIX = "未記録・自動識別 "

OPERATION_LABELS = {
    "measure": "音響測定",
    "level_check": "レベル確認",
    "calibrate": "I/O遅延測定",
}
SETUP_LABELS = {
    "placement": "音響配置メモ",
    "routing": "機器の配線メモ",
    "driver": "ドライバ名",
    "driver_version": "ドライバのバージョン",
    "driver_buffer": "動作モード・バッファサイズ",
    "input_mode": "入力端子の種類",
    "input_gain": "入力ゲインのメモ",
    "output_gain": "出力ゲインのメモ",
    "dsp": "機器内の音声処理（DSP）",
    "connection_id": "今回の接続名",
}


def setup_text(key: str, value: str) -> str:
    """自動で付けた接続名は、比較できるように識別子も省略せずに示す。"""
    if key == "connection_id" and value.startswith(AUTO_CONNECTION_PREFIX):
        identifier = value.removeprefix(AUTO_CONNECTION_PREFIX)
        if re.fullmatch("[0-9a-f]{32}", identifier):
            return f"測定時の接続のみ（自動識別） {identifier}"
    return value


_STATES = {
    "completed": "完了",
    "cancelled": "中断",
    "failed": "失敗",
    "running": "完了の記録なし",
    "valid": "有効",
    "invalid": "無効",
    "unknown": "不明",
    "empty": "データなし（0標本）",
    "nonfinite": "無効な値を含むため計算できません",
    "missing": "未取得",
    "stable_provisional": "安定",
    "unstable": "不安定",
    "incompatible": "I/O遅延測定の条件が一致しません",
    "no_valid_trials": "有効な測定なし",
    "insufficient_count": "回数不足",
    "additional_trials_required": "追加の試行が必要",
    "representative_candidate": "代表候補あり",
    "rejected": "代表候補なし",
}


def state_text(value: str | None) -> str:
    return "記録なし" if value is None else _STATES.get(value, value)


# 自由記述の機器名やエラー文は翻訳しない。定義済みの診断コードだけを対応付ける。
_REASONS = {
    "window_rounds_to_zero": "診断できる長さの区間がありません。",
    "acquisition_not_valid_complete": "録音が正常に完了していません。",
    "expected_samples_unknown": "予定していた録音の長さが分かりません。",
    "recording_length_mismatch": "録音の長さが予定と異なります。",
    "recording_missing": "録音がありません。",
    "recording_empty": "録音が空です。",
    "recording_nonfinite": "録音に無効な値があります。",
    "excitation_missing": "測定信号がありません。",
    "excitation_metadata_mismatch": "測定信号と設定が一致しません。",
    "excitation_nonfinite_or_empty": "測定信号が空か、無効な値があります。",
    "pre_silence_too_short": "再生前の無音時間が0.5秒に足りません。",
    "post_silence_too_short": "再生後の録音時間が0.5秒に足りません。",
    "planned_pre_window_not_zero": "先頭の0.5秒に出力信号が含まれています。",
    "planned_tail_window_not_zero": "末尾の0.5秒に出力信号が含まれています。",
    "provisional_pre_only": "RIR測定前に測ったI/O遅延だけを使うため、補正値は暫定です。",
    "acoustic_start_unverified": "RIR測定とI/O遅延測定で、録音開始のタイミングが同じとは限りません。",
    "caller_declared_context": "機器や接続の設定は測定時の記録に基づいています。未記録の項目は確認できません。",
    "requested_count_not_reached": "有効な測定の回数が予定より少なくなっています。",
    "restart_unverified": "録音と再生を開始し直しても遅れが同じかどうかは未確認です。",
    "duplicate_stream_id": "同じ録音の識別子が複数の試行で使われています。",
    "block_mismatch": "測定ブロックのIDが一致しません。",
    "configuration_mismatch": "機器や接続の設定が一致しません。",
    "loopback_path_mismatch": "I/O遅延測定の途中で信号の経路が変わっています。",
    "analysis_mismatch": "解析の条件が異なります。",
    "loopback_search_mismatch": "I/O遅延測定の途中で主ピークを探す範囲が変わっています。",
    "no_valid_trials": "I/O遅延を求めるための有効な測定がありません。",
    "insufficient_valid_trials": "有効な測定が5回未満のため、安定性を判定できません。",
    "stability_range_exceeded": "各回の遅れの差が安定性の目安を超えました。",
    "calibration_unstable": "測定したI/O遅延にばらつきがあります。",
    "calibration_incompatible": "I/O遅延測定の条件が一致しません。",
    "calibration_no_valid_trials": "I/O遅延測定で有効な結果が得られませんでした。",
    "missing_calibration_reference": "補正に必要なI/O遅延測定の記録がありません。",
    "acoustic_stream_reuses_loopback": "I/O遅延測定とRIR測定で録音の識別子が重複しています。",
    "path_difference_reference_only": "I/O遅延測定時と経路の記録が異なるため、補正値は参考値です。",
    "acoustic_search_differs": "I/O遅延測定とRIR測定で主ピークを探した範囲が異なります。",
    "trial_order_caller_declared": "記録された試行の順番で判定しました。",
    "assessment_only_not_applied": "この判定だけでRIR測定の結果が自動的に補正されることはありません。",
    "observed_start_variation": "録音開始のタイミングにばらつきがあります。",
    "planned_trial_count_mismatch": "I/O遅延測定の予定回数が判定に必要な回数と異なります。",
    "ineligible_trials": "代表候補の判定に使えない試行があります。",
    "initial_group_already_stable": "最初の5回で既に安定していました。",
    "dominant_group_too_small": "遅れが十分に近い測定が8回に達しませんでした。",
    "ambiguous_dominant_group": "遅れが近い測定のグループが複数あり、代表値を選べません。",
    "nonrepresentative_offset_out_of_range": "グループ外の試行と代表値の差が判定基準の範囲外です。",
    "consecutive_deviations": "代表値から外れる試行が続きました。",
    "assessment_not_representative_candidate": "選んだI/O遅延測定の結果は代表候補として使えません。",
    "representative_delay_selected": "I/O遅延測定で得た代表候補を選んでいます。",
    "invalid_delay_estimate": "遅れの計算結果に無効な値があります。",
}


def diagnostic_text(code: str) -> str:
    """未知のコードは原文を残す。遅延推定は失敗の種類もコードに含む。"""
    if code.startswith("delay_estimation_failed:"):
        return f"主ピークの時刻を求められませんでした（{code.partition(':')[2]}）。"
    return _REASONS.get(code, code)
