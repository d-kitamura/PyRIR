"""録音品質・校正の診断を結果画面で説明する。保存した判定やコードは変更しない。"""

OPERATION_LABELS = {
    "measure": "音響測定",
    "level_check": "レベル確認",
    "calibrate": "I/O遅延の校正",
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
    "stable_provisional": "安定（暫定）",
    "unstable": "不安定",
    "incompatible": "校正の条件が一致しません",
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
    "provisional_pre_only": "測定前の校正だけを使うので、補正値は暫定です。",
    "acoustic_start_unverified": "本測定でも校正と同じタイミングで録音が始まるとは限りません。",
    "caller_declared_context": "機器と接続の情報には、測定時に入力した内容を使っています。",
    "requested_count_not_reached": "有効な測定の回数が予定より少なくなっています。",
    "restart_unverified": "録音と再生を開始し直しても遅れが同じかどうかは未確認です。",
    "duplicate_stream_id": "同じ録音の識別子が複数の試行で使われています。",
    "block_mismatch": "測定ブロックのIDが一致しません。",
    "configuration_mismatch": "機器や接続の設定が一致しません。",
    "loopback_path_mismatch": "校正の途中で信号の通り道が変わっています。",
    "analysis_mismatch": "解析の条件が異なります。",
    "loopback_search_mismatch": "校正の途中で主ピークを探す範囲が変わっています。",
    "no_valid_trials": "校正に使える測定がありません。",
    "insufficient_valid_trials": "有効な測定が5回未満のため、安定性を判定できません。",
    "stability_range_exceeded": "各回の遅れの差が安定性の目安を超えました。",
    "calibration_unstable": "校正で測った遅れにばらつきがあります。",
    "calibration_incompatible": "校正の条件が一致しません。",
    "calibration_no_valid_trials": "校正で有効な結果が得られませんでした。",
    "missing_calibration_reference": "補正に必要な校正情報がありません。",
    "acoustic_stream_reuses_loopback": "校正と本測定で録音の識別子が重複しています。",
    "path_difference_reference_only": "校正時と信号の通り道が異なるため、補正値は参考です。",
    "acoustic_search_differs": "校正と本測定で主ピークを探した範囲が異なります。",
    "trial_order_caller_declared": "記録された試行の順番で判定しました。",
    "assessment_only_not_applied": "この判定だけで本測定に補正がかかることはありません。",
    "observed_start_variation": "録音開始のタイミングにばらつきがあります。",
    "planned_trial_count_mismatch": "校正の予定回数が判定に必要な回数と異なります。",
    "ineligible_trials": "代表候補の判定に使えない試行があります。",
    "initial_group_already_stable": "最初の5回で既に安定していました。",
    "dominant_group_too_small": "遅れが十分に近い測定が8回に達しませんでした。",
    "ambiguous_dominant_group": "遅れが近い測定のグループが複数あり、代表値を選べません。",
    "nonrepresentative_offset_out_of_range": "グループ外の試行と代表値の差が判定基準の範囲外です。",
    "consecutive_deviations": "代表値から外れる試行が続きました。",
    "assessment_not_representative_candidate": "選んだ校正結果を代表候補として使えません。",
    "representative_delay_selected": "校正で得た代表候補を選んでいます。",
    "invalid_delay_estimate": "遅れの計算結果に無効な値があります。",
}


def diagnostic_text(code: str) -> str:
    """未知のコードは原文を残す。遅延推定は失敗の種類もコードに含む。"""
    if code.startswith("delay_estimation_failed:"):
        return f"主ピークの時刻を求められませんでした（{code.partition(':')[2]}）。"
    return _REASONS.get(code, code)
