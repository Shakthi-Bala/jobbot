from checks.numbers_match import without_versions, version_metric_suffix


def test_cpp_standard_before_ceres_backend_is_not_a_count():
    text = 'Built a C++17 Ceres sliding-window backend: 0.156 m mean ATE'
    assert without_versions(text, {('c++', '17')}, claim=True) == (
        'Built a  Ceres sliding-window backend: 0.156 m mean ATE')


def test_cpp_counts_and_units_remain_claims():
    for after in (' cameras', ' ms latency', ' Ceres experiments', ' Ceres sliding-window backends'):
        assert version_metric_suffix(after)
