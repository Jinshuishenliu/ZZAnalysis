#include "ZZAnalysis/AnalysisStep/interface/Comparators.h"
#include "ZZAnalysis/AnalysisStep/interface/HIG25003LeptonSelection.h"
#include "DataFormats/Candidate/interface/LeafCandidate.h"

#include <iostream>
#include <stdexcept>
#include <string>

namespace {
  void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
  }

  pat::CompositeCandidate makeCandidate(int channel, double mass, double zMass, float signal, float background) {
    reco::CompositeCandidate firstZ;
    reco::CompositeCandidate secondZ;
    const reco::LeafCandidate lepton(0, reco::Candidate::LorentzVector(10., 0., 0., 10.));
    firstZ.addDaughter(lepton);
    firstZ.addDaughter(lepton);
    firstZ.setP4(reco::Candidate::LorentzVector(0., 0., 0., zMass));
    secondZ.addDaughter(lepton);
    secondZ.addDaughter(lepton);
    secondZ.setP4(reco::Candidate::LorentzVector(0., 0., 0., 30.));
    pat::CompositeCandidate candidate;
    candidate.addDaughter(firstZ, "Z1");
    candidate.addDaughter(secondZ, "Z2");
    candidate.setP4(reco::Candidate::LorentzVector(0., 0., 0., mass));
    candidate.addUserFloat("candChannel", channel);
    candidate.addUserFloat("p_GG_SIG_kappaTopBot_1_ghz1_1_MCFM", signal);
    candidate.addUserFloat("p_QQB_BKG_MCFM", background);
    return candidate;
  }
}

int main() {
  pat::CompositeCandidateCollection candidates;
  candidates.push_back(makeCandidate(14641, 250., 91., 1., 9.));
  candidates.push_back(makeCandidate(28561, 250., 80., 9., 1.));
  candidates.push_back(makeCandidate(14641, 250., 80., 9., 1.));
  candidates.push_back(makeCandidate(14641, 260., 80., 9., 1.));
  candidates.push_back(makeCandidate(-14641, 250., 91., 1., 1.));
  Comparators::BestCandComparator comparator(candidates, Comparators::byBestKD);
  require(!comparator.isEquivalent(candidates[0], candidates[1]), "4e and 4mu are not equivalent");
  require(!comparator.isEquivalent(candidates[1], candidates[0]), "equivalence must be symmetric");
  require(comparator.isEquivalent(candidates[0], candidates[2]), "same-flavour pairing tie");
  require(!comparator.isEquivalent(candidates[0], candidates[3]), "different four-lepton masses");
  require(!comparator.isEquivalent(candidates[4], candidates[4]), "same-sign control candidate");
  require(comparator(1, 0) && !comparator(0, 1), "different final states must use KD");
  require(comparator(0, 2) && !comparator(2, 0), "pairing tie must use closest Z1 mass");
  require(comparator(3, 0) && !comparator(0, 3), "different four-lepton masses must use KD");
  require(passHIG25003LeptonAcceptance(11, 8., 2.45), "electron acceptance");
  require(!passHIG25003LeptonAcceptance(13, 8., 2.45), "muon acceptance must stop at 2.4");
  require(!passHIG25003LeptonAcceptance(11, 7., 0.), "electron threshold is strict");
  require(!passHIG25003LeptonAcceptance(13, 5., 0.), "muon threshold is strict");
  require(passHIG25003LeptonVertex(3., -0.4, -0.9), "signed impact parameter acceptance");
  require(!passHIG25003LeptonVertex(3., -0.6, 0.), "negative dxy must be cut");
  require(!passHIG25003LeptonVertex(3., 0., -1.1), "negative dz must be cut");
  require(!passHIG25003LeptonVertex(4., 0., 0.), "SIP threshold is strict");
  std::cout << "HIG25003 comparator regression: PASS" << std::endl;
}
