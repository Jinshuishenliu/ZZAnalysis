#include <ZZAnalysis/AnalysisStep/test/ZpXEstimation/include/FakeRates.h>
#include <cmath>
#include <stdexcept>

FakeRates::FakeRates(TString filename): input_file_FR(TFile::Open(filename))
{
   if (!input_file_FR || input_file_FR->IsZombie())
      throw std::runtime_error("Cannot open fake-rate file: " + std::string(filename.Data()));
   const TString prefix = filename.Contains("OS") ? "FR_OS_" : filename.Contains("SS") ? "FR_SS_" : "";
   if (prefix.IsNull()) throw std::runtime_error("Fake-rate filename must identify OS or SS");
   g_FR_mu_EB = dynamic_cast<TGraph*>(input_file_FR->Get(prefix + "muon_EB"));
   g_FR_mu_EE = dynamic_cast<TGraph*>(input_file_FR->Get(prefix + "muon_EE"));
   g_FR_e_EB = dynamic_cast<TGraph*>(input_file_FR->Get(prefix + "electron_EB"));
   g_FR_e_EE = dynamic_cast<TGraph*>(input_file_FR->Get(prefix + "electron_EE"));
   if (!g_FR_mu_EB || !g_FR_mu_EE || !g_FR_e_EB || !g_FR_e_EE)
      throw std::runtime_error("Missing fake-rate graphs in " + std::string(filename.Data()));
}

FakeRates::~FakeRates() { delete input_file_FR; }

float FakeRates::getRate(float pt, float eta, int id, int variation)
{
   const int flavour = std::abs(id);
   if (!std::isfinite(pt) || !std::isfinite(eta) ||
       (flavour != 11 && flavour != 13) || pt <= (flavour == 11 ? 7.f : 5.f))
      throw std::runtime_error("Fake-rate lookup outside the lepton acceptance");
   TGraph* graph = flavour == 11 ? (std::abs(eta) < 1.479 ? g_FR_e_EB : g_FR_e_EE)
                                : (std::abs(eta) < 1.2 ? g_FR_mu_EB : g_FR_mu_EE);
   int bin = -1;
   bool intervals = graph->GetN() > 0;
   for (int index = 0; index < graph->GetN(); ++index) intervals = intervals && graph->GetErrorX(index) > 0.;
   if (intervals) {
      for (int index = 0; index < graph->GetN(); ++index) {
         const double low = graph->GetX()[index] - graph->GetErrorX(index);
         const double high = graph->GetX()[index] + graph->GetErrorX(index);
         if (!std::isfinite(low) || !std::isfinite(high) || high <= low ||
             (index > 0 && std::abs(low - graph->GetX()[index - 1] - graph->GetErrorX(index - 1)) > 1.e-5))
            throw std::runtime_error("Invalid or noncontiguous fake-rate graph intervals");
         if (pt >= low && (pt < high || index == graph->GetN() - 1)) bin = index;
      }
   } else {
      const float boundaries[] = {7.f, 10.f, 20.f, 30.f, 40.f, 50.f};
      if (graph->GetN() != (flavour == 11 ? 6 : 7))
         throw std::runtime_error("Fake-rate graph needs explicit intervals or the legacy bin count");
      bin = 0;
      while (bin < 6 && pt >= boundaries[bin]) ++bin;
      if (flavour == 11) --bin;
   }
   if (bin < 0 || bin >= graph->GetN()) throw std::runtime_error("Fake-rate graph bin is missing");
   const double value = graph->GetY()[bin] + variation * graph->GetErrorY(bin);
   if (!std::isfinite(value) || value < 0. || value >= 1.)
      throw std::runtime_error("Invalid fake rate or variation: require finite 0 <= f < 1 before f/(1-f)");
   return value;
}

float FakeRates::GetFakeRate(float pt, float eta, int id) { return getRate(pt, eta, id, 0); }
float FakeRates::GetFakeRate_Up(float pt, float eta, int id) { return getRate(pt, eta, id, 1); }
float FakeRates::GetFakeRate_Dn(float pt, float eta, int id) { return getRate(pt, eta, id, -1); }
