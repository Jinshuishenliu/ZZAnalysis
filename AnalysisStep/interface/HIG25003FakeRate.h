#ifndef ZZANALYSIS_HIG25003FAKERATE_H
#define ZZANALYSIS_HIG25003FAKERATE_H

#include <cmath>
#include <stdexcept>
#include <vector>

namespace hig25003 {
struct FakeRateBin {
  double low, high, passing, failing, passingVariance, failingVariance;
  double value() const { return passing / (passing + failing); }
  double error() const {
    const double total = passing + failing;
    return std::sqrt((failing * failing * passingVariance + passing * passing * failingVariance) /
                     (total * total * total * total));
  }
  bool stable() const {
    if (!std::isfinite(passing) || !std::isfinite(failing) || passing <= 0. || failing <= 0. ||
        !std::isfinite(passingVariance) || !std::isfinite(failingVariance) ||
        passingVariance < 0. || failingVariance < 0.) return false;
    return std::isfinite(error()) && value() - error() >= 0. && value() + error() < 1.;
  }
};

inline std::vector<FakeRateBin> mergeUnstableFakeRateBins(std::vector<FakeRateBin> bins) {
  if (bins.empty()) throw std::runtime_error("Empty fake-rate measurement");
  for (unsigned int index = 1; index < bins.size(); ++index) {
    if (bins[index - 1].high != bins[index].low)
      throw std::runtime_error("Noncontiguous fake-rate bins");
  }
  while (true) {
    int unstable = -1;
    for (int index = static_cast<int>(bins.size()) - 1; index >= 0; --index) {
      if (!bins[index].stable()) { unstable = index; break; }
    }
    if (unstable < 0) return bins;
    if (bins.size() == 1) throw std::runtime_error("Fake-rate measurement unresolved after merging");
    const int left = unstable > 0 ? unstable - 1 : 0;
    auto& merged = bins[left];
    const auto& right = bins[left + 1];
    merged.high = right.high;
    merged.passing += right.passing;
    merged.failing += right.failing;
    merged.passingVariance += right.passingVariance;
    merged.failingVariance += right.failingVariance;
    bins.erase(bins.begin() + left + 1);
  }
}
}
#endif
