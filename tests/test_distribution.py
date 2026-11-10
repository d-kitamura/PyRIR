"""インストールした配布物から公開モジュールを利用できることを確認する。"""

from importlib import metadata

import numpy as np
import scipy
from scipy.fft import irfft, rfft

from pyrir.arrays import excitation_reference
from pyrir.config import MeasurementConfig


def test_installed_distribution_and_numerical_dependencies() -> None:
    """DSPの受入試験とは別に、wheelと必須依存の接続を確認する。"""
    assert metadata.version("pyrir") == "0.1.0.dev0"
    assert np.__version__ == "2.3.5"
    assert scipy.__version__ == "1.17.0"
    assert MeasurementConfig().sample_counts().total_samples == 720_000
    reference = excitation_reference(np.array([0.0, 0.25, -0.5, 0.0], dtype=np.float32))
    np.testing.assert_allclose(irfft(rfft(reference), n=len(reference)), reference, atol=1e-15)
