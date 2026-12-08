#include "ZZAnalysis/AnalysisStep/interface/HIG25003FakeRate.h"
#include "ZZAnalysis/AnalysisStep/interface/HIG25003LeptonSelection.h"
#include <cassert>
#include <stdexcept>

int main() {
  const hig25003::FakeRateBin stable{5., 10., 20., 80., 20., 80.};
  assert(stable.stable());
  assert(std::abs(stable.value() - .2) < 1e-12);
  const auto merged = hig25003::mergeUnstableFakeRateBins({stable, {10., 20., -1., 10., 1., 10.}});
  assert(merged.size() == 1 && merged[0].low == 5. && merged[0].high == 20.);
  assert(merged[0].passing == 19. && merged[0].failing == 90.);
  bool rejected = false;
  try { hig25003::mergeUnstableFakeRateBins({}); }
  catch (std::runtime_error const&) { rejected = true; }
  assert(rejected);
  assert(passHIG25003LeptonVertex(3.9, .49, .99));
  assert(!passHIG25003LeptonVertex(4., .1, .1));
  return 0;
}
