"""配列の形状・量子化参照・原データ保持という境界規約を検証する。"""

import numpy as np
import pytest
from numpy.testing import assert_array_equal

from pyrir.arrays import excitation_reference, to_analysis_samples


@pytest.mark.parametrize("dtype", [np.float32, np.float64, ">f4", ">f8"])
def test_analysis_copy_preserves_values_and_owns_native_memory(dtype):
    source = np.array([0.0, -0.25, 1.5, -2.0], dtype=dtype)
    result = to_analysis_samples(source)

    assert result.dtype == np.dtype(np.float64)
    assert result.dtype.isnative
    assert result.flags.c_contiguous
    assert result.flags.owndata
    assert not np.shares_memory(result, source)
    assert_array_equal(result, [0.0, -0.25, 1.5, -2.0])
    result[0] = 7.0
    assert source[0] == 0.0
    source[1] = 0.5
    assert result[1] == -0.25


def test_noncontiguous_readonly_input_is_not_modified():
    backing = np.array([0.0, 8.0, -0.5, 9.0, 0.25, 10.0], dtype=np.float32)
    source = backing[::2]
    source.flags.writeable = False
    result = to_analysis_samples(source, name="recording")

    assert result.flags.c_contiguous
    assert result.flags.writeable
    assert not np.shares_memory(result, backing)
    assert_array_equal(result, [0.0, -0.5, 0.25])
    assert_array_equal(backing, [0.0, 8.0, -0.5, 9.0, 0.25, 10.0])
    assert not source.flags.writeable


def test_zero_recording_is_preserved_for_later_diagnosis():
    result = to_analysis_samples(np.zeros(4, dtype=np.float32))
    assert_array_equal(result, [0.0, 0.0, 0.0, 0.0])


@pytest.mark.parametrize(
    "source",
    [
        [0.0, 0.5],
        np.array([0, 1], dtype=np.int16),
        np.array([0, 1], dtype=np.uint32),
        np.array([False, True]),
        np.array([0.0, 0.5], dtype=np.float16),
        np.array([0.0, 0.5], dtype=np.complex128),
        np.array([0.0, 0.5], dtype=object),
        np.ma.array([0.0, 0.5], mask=[False, True]),
        np.ma.array([0.0, 0.5], mask=False),
    ],
)
def test_implicit_type_and_metadata_conversion_is_rejected(source):
    with pytest.raises(TypeError, match="recording"):
        to_analysis_samples(source, name="recording")


@pytest.mark.parametrize(
    "source",
    [
        np.array(0.5),
        np.empty(0, dtype=np.float64),
        np.array([[0.0], [0.5]], dtype=np.float32),
        np.array([[0.0, 0.5]], dtype=np.float64),
        np.array([0.0, np.nan]),
        np.array([0.0, np.inf]),
        np.array([0.0, -np.inf]),
    ],
)
def test_invalid_shapes_and_nonfinite_values_are_rejected(source):
    with pytest.raises(ValueError, match="recording"):
        to_analysis_samples(source, name="recording")


def test_reference_uses_quantized_output_not_ideal_float64():
    # 0.1はfloat32へ丸めると別の値になる。その丸めた値が実参照である。
    output = np.array([0.0, 0.1, -0.1, 0.0], dtype=np.float32)
    reference = excitation_reference(output)

    assert reference[1] == float(output[1])
    assert reference[1] != 0.1
    assert_array_equal(reference, [0.0, float(output[1]), -float(output[1]), 0.0])
    assert not np.shares_memory(reference, output)
    reference[1] = 0.75
    assert output[1] == np.float32(0.1)


def test_reference_accepts_full_scale_and_smallest_nonzero_float32():
    tiny = np.nextafter(np.float32(0), np.float32(1))
    for output in (
        np.array([-1.0, 0.0, 1.0], dtype=np.float32),
        np.array([0.0, tiny, 0.0], dtype=np.float32),
    ):
        reference = excitation_reference(output)
        assert_array_equal(reference, output.astype(np.float64))


def test_reference_accepts_noncontiguous_readonly_float32_with_other_byte_order():
    output = np.array([0.0, 8.0, 0.5, 9.0, -0.5], dtype=">f4")[::2]
    output.flags.writeable = False
    reference = excitation_reference(output)
    assert reference.dtype == np.dtype(np.float64)
    assert reference.flags.c_contiguous
    assert reference.flags.owndata
    assert_array_equal(reference, [0.0, 0.5, -0.5])


def test_unquantized_float64_cannot_be_an_output_reference():
    with pytest.raises(TypeError, match="actual float32"):
        excitation_reference(np.array([0.0, 0.1], dtype=np.float64))


@pytest.mark.parametrize(
    "output",
    [
        np.zeros(3, dtype=np.float32),
        np.array([0.0, 1.01], dtype=np.float32),
        np.array([-1.01, 0.0], dtype=np.float32),
        np.array([0.0, np.nan], dtype=np.float32),
        np.empty(0, dtype=np.float32),
        np.array([[0.0, 0.5]], dtype=np.float32),
    ],
)
def test_invalid_output_reference_is_rejected(output):
    with pytest.raises(ValueError, match="output_samples"):
        excitation_reference(output)
