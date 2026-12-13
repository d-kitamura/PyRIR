# 調査資料と照合記録

2026-12-13（日本時間）　[残響時間の計算案と独立検算](p7-4-reverberation.md) ／ [文献台帳](../references.md) ／ [判断 D081](../decisions.md#d081)

**読めた範囲と限界**　利用者が添付したGeminiの文献リストを起点に、規格の書誌・要旨、著者稿、大学の研究資料、著者公開の数式モデル、公開ツールの説明・一部の実装を比較した。規格本文、Schroeder・Chu・Lundeby・Guskiらの原著本文、日本建築学会のコラムは今回直接確認できなかった。原著の具体的な手順や規格の要求と断定せず、資料間で食い違う箇所は明記する。網羅的な系統的レビューではない。

添付ファイル名は `schroeder_integration_references-v2.md`。SHA-256は `fb7471b04e50585c54c4d09befb8e450e9f4f08f7c4976f11abd8ad5160a29ef`。添付資料や論文をリポジトリに転載していない。

<a name="standards"></a>

## 1　規格の役割と確認水準

今回照合できた規格の資料はRelatonの書誌レコード。発行年、対象、要旨と規格発行元へのリンクを区別した。ISO・IECのサイトで現行性や細則を直接再確認したものではない。

- **R07　演奏空間**　[ISO 3382-1:2009](https://www.iso.org/standard/40979.html) の[書誌・要旨](https://github.com/relaton/relaton-data-iso/blob/36ec0f2766038c98d778851c27fea08074f9ffbe/data/iso-3382-1-2009.yaml)。演奏空間の残響時間と他の室内音響指標を扱う。測定装置、測定範囲、評価・報告も対象。
- **R08　一般の室**　[ISO 3382-2:2008](https://www.iso.org/standard/36201.html) の[書誌・要旨](https://github.com/relaton/relaton-data-iso/blob/36ec0f2766038c98d778851c27fea08074f9ffbe/data/iso-3382-2-2008.yaml)と[正誤票 Cor 1:2009 の書誌](https://github.com/relaton/relaton-data-iso/blob/36ec0f2766038c98d778851c27fea08074f9ffbe/data/iso-3382-2-2008-cor-1-2009.yaml)。自宅や教室での検討に優先。測定点数や測定法も対象なので、1件のIRから時間を出せただけで室全体の規格値とは言えない。[正誤票本文](https://www.iso.org/standard/54029.html)は未確認。[Part 1のDIS](https://github.com/relaton/relaton-data-iso/blob/36ec0f2766038c98d778851c27fea08074f9ffbe/data/iso-dis-3382-1.yaml)・[Part 2のPWI](https://github.com/relaton/relaton-data-iso/blob/36ec0f2766038c98d778851c27fea08074f9ffbe/data/iso-pwi-3382-2.yaml)は発行版の要求として扱わない。
- **R06　スイープを用いた測定の前提**　[ISO 18233:2006](https://www.iso.org/standard/40408.html) の[書誌・要旨](https://github.com/relaton/relaton-data-iso/blob/36ec0f2766038c98d778851c27fea08074f9ffbe/data/iso-18233-2006.yaml)。線形性・時間不変性、励振・信号処理・環境管理が関係する。[PyRIRの反復平均](p7-3-sweep-averaging.md)で雑音が減っても、時変な部屋の反射や高域の相殺を一括して補正はできない。
- **R23　帯域フィルタ**　[IEC 61260-1:2014](https://webstore.iec.ch/publication/5063) の[書誌・要旨](https://github.com/relaton/relaton-data-iec/blob/95643d6445519595b24955ec9ca5c7549883a44f/data/iec-61260-1-2014.yaml)。基数10を採る。公称中心の選択や−3 dB点の一致だけでクラス適合を宣言しない。

**規格の節の読み分け**　[Re:sonus の対応表](https://github.com/resonus-cz/resonus-room/blob/8ae2878b946577faba8a0b144c6e3ddaf719fdbb/docs/COMPLIANCE.md#L19-L28)と[設計上の留保](https://github.com/resonus-cz/resonus-room/blob/8ae2878b946577faba8a0b144c6e3ddaf719fdbb/docs/DECISIONS.md#L54-L66)、[phonometry の解説](https://github.com/jmrplens/phonometry/blob/0745c209fd3e0f36068004eac8782b3c82317783/docs/buildings/rooms/room-acoustics.md#L58-L108)を二次資料として利用。Part 1 §5.3.3、Part 2 §5.3が積分法、§6が評価区間の照合先。添付の「Part 2 Annex Bに積分手順」はそのまま採用しない。同対応表は附属書Bを非直線性と曲率、Cを回帰としている。Part 2の細項番号も原本で再確認する。

**余裕と帯域幅**　[phonometryの解説の雑音節](https://github.com/jmrplens/phonometry/blob/0745c209fd3e0f36068004eac8782b3c82317783/docs/buildings/rooms/room-acoustics.md#L330-L386)は20／30 dBの回帰幅に15 dBを加えた35／45 dBを挙げ、ソフト独自のさらに厳しい判定値を区別する。Re:sonusの対応表には順方向の $BT>16$ がある。いずれも二次資料。帯域内ピーク対雑音比、減衰曲線の余裕、補正項の相対量は一般には異なる。PyRIRの初版案では補正項と局所パワーの両方を検査する。規格の適用条件と補正項の有無による違いは未確定。

## 2　論文と公開研究資料

### 基礎と雑音処理

- **R09　M. R. Schroeder (1965)**, [New Method of Measuring Reverberation Time](https://doi.org/10.1121/1.1909343), JASA 37(3), 409–412。書誌を[著者公開のHybridRIR参考文献](https://github.com/daniele-salvati/HybridRIR/blob/4a2f5ee67cd8c6dd935f4ed405ee236030be01ac/README.md#references)と[別の参考文献表](https://github.com/jmrplens/phonometry/blob/0745c209fd3e0f36068004eac8782b3c82317783/docs/buildings/rooms/room-acoustics.md#L825-L837)で照合。pyratoの `schroeder_integration` の引用は37(6), 1187で一致しない。ここでは37(3)を調査対象とした。白色入力に対する等価性は有限和の期待値から独立に導出した。
- **R20　W. T. Chu (1978)**, *Comparison of reverberation measurements using Schroeder's impulse method and decay-curve averaging method*, JASA 63(5), 1444–1450。pyratoの教材・API文書を通して平均二乗雑音の減算を確認。推定に必ず末尾10%を使うという原著の指定は確認していない。
- **R10　A. Lundeby, T. E. Vigran, H. Bietz, M. Vorländer (1995)**, *Uncertainties of Measurements in Room Acoustics*, Acustica 81(4), 344–355。書誌をHybridRIR、[AARAEの交点推定の説明](https://github.com/densilcabrera/aarae/blob/15f78ad97fa4ce3e673eddc3f6c672ef3923523c/Toolboxes%20%26%20general%20utilities/lundebycrosspoint.m#L1-L34)と照合。交点法の考え方と反復の実例を確認。原著が許容する平均区間や反復打切り条件の逐条照合は残る。
- **R21　M. Guski, M. Vorländer (2014)**, [Comparison of Noise Compensation Methods for Room Acoustic Impulse Response Evaluations](https://doi.org/10/f5vxx2), Acta Acustica united with Acustica 100, 320–327。pyratoの併用法の文書が挙げる書誌・短縮DOI。掲載論文の実験条件、成績や優劣は未確認。補正の理由は独立導出と数値例で評価した。
- **R22　C. C. J. M. Hak, R. H. C. Wenmaekers, L. C. J. van Luxemburg (2012)**, [Measuring Room Impulse Responses: Impact of the Decay Range on Derived Room Acoustic Parameters](https://doi.org/10.3813/aaa.918574), Acta Acustica united with Acustica 98(6), 907–915。phonometryの参考文献経由。利用可能な減衰幅と指標の偏りを照合する候補。ソフト独自のしきい値をこの論文の結論として引用しない。

### 添付外の照合資料と別解

- **G. Götz, R. Falcón Pérez, S. J. Schlecht, V. Pulkki (2022)**, [Neural network for multi-exponential sound energy decay analysis](https://doi.org/10.1121/10.0013416), JASA 152(2), 942–953。[著者公開資料](https://github.com/georg-goetz/DecayFitNet/tree/01daf3e7bbfd637aa1269bbca0cab7f445db0d5d)の [decayModel](https://github.com/georg-goetz/DecayFitNet/blob/01daf3e7bbfd637aa1269bbca0cab7f445db0d5d/matlab/decayModel.m) を確認。有限上端に対応する指数項の差、残りの標本数に比例する雑音、複数の減衰の和が独立導出と整合する。末標本と排他端の規約までは同一視しない。論文本文や学習モデルの性能は未確認。初版は曲がりを可視化し、単一の直線で説明できない例を示す。
- **H. W. Löllmann, E. Yilmaz, M. Jeub, P. Vary**, [An Improved Algorithm for Blind Reverberation Time Estimation](https://github.com/densilcabrera/aarae/blob/15f78ad97fa4ce3e673eddc3f6c672ef3923523c/Toolboxes%20%26%20general%20utilities/Release_RT_estimation_MatlabFileExchange/loellmann10a.pdf)。公開PDFの序論・§II式(4)～(7)を確認。振幅が $e^{-\rho t}$ で減るモデルなら平均二乗は $e^{-2\rho t}$、$T=3\ln(10)/\rho$。本案の $\beta=2\rho$ と整合。音声から推定する最尤法と測定IRの逆積分を区別した。
- **D. Johnson, A. Harker, H. Lee**, [HAART: a New Impulse Response Toolbox for Spatial Audio Research](https://github.com/APL-Huddersfield/HAART/blob/af20be59719f1274b202f40db72254eb57f22a29/HAART_Author%20Accepted%20Manuscript.pdf)。著者稿§§2.3–2.4で開始検出、T20・T30・EDT、オクターブ等の帯域別評価を確認。雑音補正の詳細の根拠には使わない。
- **K. Prawdaら**、[Room impulse response cropping with unimodal regression of the covariance](https://github.com/KPrawda/RIR-cropping/tree/3aa0c46eb3f9053b57b23290fe1ca2a88e84b9e0)。公開READMEの投稿時抄録のみ。2本のIRの共分散を利用する方法は、残響形状や雑音床の推定に強く依存しない別候補。単発測定にも使えることを優先し、平均済みの1本を複製して2本とする方法は採らない。
- **E. Peñas Balart (2026)**, [Extrapolación de respuestas impulsionales de recintos acústicos usando aprendizaje profundo](https://github.com/eduardpenas/TFG-DECOR-Extrapolacion-RIR/blob/46129a41d535458af6f1af932669fcdeb47d6e54/memoria/main.pdf)。学位課題、§2.1の式(2.3)～(2.5)を参照。連続積分・離散逆和と正規化後の10 logの関係を照合。**G. G. Caminos, M. Nocito (2023)**, [Software Development for RIRs Processing](https://github.com/martin-nct/RIR-processing/blob/3e94781ba660e5a36386c4a8160dffe4522860d8/TP10%20-%20Caminos%2C%20Nocito%20-%201C%202023%20-%20v1.pdf)、授業報告§§3.3–3.5の低域のフィルタ残響と交点反復の説明も照合した。両者は補助資料として扱う。

<a name="methods"></a>

## 3　公開手法を照合して分かった相違

**R15　pyrato 1.1.0**　[配布情報](https://pypi.org/project/pyrato/1.1.0/)と [edc.py](https://github.com/pyfar/pyrato/blob/034c8604d4d94915e72cf9091e790d6c1dd64580/pyrato/edc.py#L680-L854)、[parameters.py](https://github.com/pyfar/pyrato/blob/034c8604d4d94915e72cf9091e790d6c1dd64580/pyrato/parameters.py#L73-L102)を照合。取得したwheelのSHA-256は `e08e2c71f841c1ce1ecec479587bbf26dd3310b02d6280fa3213285c191118a4`。上記2ファイルが配布物と一致することを確認した。外部パッケージをPyRIRに導入・組み込み・実行していない。

1. **補正の尺度**　[pyrato教材の§§4.1～4.6](https://github.com/pyfar/pyrato/blob/034c8604d4d94915e72cf9091e790d6c1dd64580/examples/energy_decay_curves_and_reverberation_time.ipynb)と[pyfarの講義例](https://github.com/pyfar/gallery/blob/bb0972eea98e5f571241ac7a3e0b1abbe1308394/docs/gallery/interactive/pyrato_introduction.ipynb)では、連続積分の表記に続いて補完項に標本化周波数を掛けている。API文書の連続式はその係数を含まない。標本和の実装なら周波数の因子が要る。PyRIR案は秒を単位とする離散和と等比級数をそろえた。
2. **雑音パワーの定義**　記号が振幅・パワーのどちらを指すかで二乗が変わる。初版では平均二乗 $P_N$ と定義し、再び二乗しない。pyratoの併用法は減算処理を交点の反復より先に呼ぶ。初版案は反復後に確定した同じ雑音推定で減算と交点を扱う。初期推定と最終推定で結果が変わり得る。
3. **負の寄与**　D. CabreraのAARAE [ReverberationTimeIR2](https://github.com/densilcabrera/aarae/blob/15f78ad97fa4ce3e673eddc3f6c672ef3923523c/Analysers/Reverberation/ReverberationTimeIR2.m#L477-L566)には雑音減算後に負の標本を0にして積算する分岐がある。単調な曲線を得られる反面、[本調査§5.3](p7-4-reverberation.md)の正規雑音の反例から、初版ではこの丸めを避ける。
4. **交点と回帰範囲**　[AARAEの交点推定](https://github.com/densilcabrera/aarae/blob/15f78ad97fa4ce3e673eddc3f6c672ef3923523c/Toolboxes%20%26%20general%20utilities/lundebycrosspoint.m)は原著と平滑化が異なる旨を明記。帯域別の成否・後期傾きと最終回帰を分けている。[積分終端と評価範囲を変える検討例](https://github.com/densilcabrera/aarae/blob/15f78ad97fa4ce3e673eddc3f6c672ef3923523c/Analysers/Reverberation/ReverbTime_TruncEvalRange.m)も確認。pyratoのT60は−5 ～ −65 dBの選択肢。pyratoは最も近い点を探し下端を含めないが、AARAEでは閾値への初到達点を使い両端を含む。非単調・粗い時間刻みで差が生じるため、初版では後者と決めて検査する。

これらは挙動と数式の比較。pyrato・phonometryのMIT、AARAEの各ファイルの利用条件、Re:sonusのAGPL等を踏まえ、ソース・図・説明文は取り込まず独立に設計する。各ツールとの数値一致はまだ検査していない。

<a name="open"></a>

## 4　次に原本で確かめること

- 今回はネットワークの通信先制限により、ISO、Crossref、出版社、J-STAGE、建築学会等の本文を直接取得できなかった。GitHubとPyPIの公開資料を利用した。主要原著では特に、暗騒音推定の適用条件、Lundebyの反復手順・推奨範囲、Guskiらの比較での誤差指標・信号条件を確認する。
- 優先する規格箇所はISO 3382-2の正誤票、両部の§5.3・§6、帯域フィルタと短残響、Part 2の附属書B・C。補正項があるときとないときの余裕の要求、曲がりの判定、規格の版・改訂状況を原本で確認する。IEC 61260-1の許容マスクと検証手順を別に調べる。
- 添付のB&K Technical Review（1966）、日本建築学会のベンチマークとコラム1・2、日本音響エンジニアリングの解説、国内3論文は今回書誌・本文を独立確認できず、確認候補として残す。ベンチマークを入手できたらIRの開始・終端、帯域フィルタ、雑音補正、回帰端点を合わせ、比較値と差の理由を記録する。JIS A 1409は残響室での吸音率測定の文脈であり、一般室の時間推定の根拠には使わない。
