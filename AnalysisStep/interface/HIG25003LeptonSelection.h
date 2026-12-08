#ifndef ZZANALYSIS_HIG25003LEPTONSELECTION_H
#define ZZANALYSIS_HIG25003LEPTONSELECTION_H

#include <cmath>

inline bool passHIG25003LeptonAcceptance(int pdgId, double pt, double eta) {
  if (!std::isfinite(pt) || !std::isfinite(eta)) return false;
  if (std::abs(pdgId) == 11) return pt > 7. && std::abs(eta) < 2.5;
  if (std::abs(pdgId) == 13) return pt > 5. && std::abs(eta) < 2.4;
  return false;
}

inline bool passHIG25003LeptonVertex(double sip, double dxy, double dz) {
  return std::abs(sip) < 4. && std::abs(dxy) < 0.5 && std::abs(dz) < 1.;
}

#endif
