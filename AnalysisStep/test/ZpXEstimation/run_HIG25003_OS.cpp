// C++
#include <cstdlib>
#include <cmath>
#include <iostream>

// ROOT
#include "TString.h"
#include "TSystem.h"

// Z+X
#include <ZZAnalysis/AnalysisStep/test/ZpXEstimation/include/OSmethod.h>
#include <ZZAnalysis/AnalysisStep/test/ZpXEstimation/src/setTDRStyle.cpp>

namespace
{
   TString makeInputPath(TString basePath, const TString& sampleName)
   {
      if (!basePath.EndsWith("/")) basePath += "/";
      return basePath + sampleName + "/ZZ4lAnalysis.root";
   }

   bool requireInput(const TString& label, const TString& path)
   {
      if (!gSystem->AccessPathName(path)) return true;
      std::cerr << "[ERROR] Missing " << label << " input: " << path << std::endl;
      return false;
   }

   void printUsage(const char* executable)
   {
      std::cout
         << "Usage: " << executable << " [basePath] [tag] [lumi] [dataSample] [wzSample] [zzSample] [ttbarSample] [dySample] [fitMin fitMax]\n"
         << "Defaults: basePath=. tag=HIG25003_2018 lumi=59.74 dataSample=AllData wzSample=WZTo3LNu zzSample=ZZTo4l ttbarSample=TTTo2L2Nu dySample=DYJetsToLL_M50\n"
         << "Nominal output uses weighted CR histograms. Optional fitMin fitMax enables a diagnostic fit, not an extrapolated nominal prediction."
         << std::endl;
   }
}

int main(int argc, char *argv[])
{
   if (argc > 1 && (TString(argv[1]) == "-h" || TString(argv[1]) == "--help"))
   {
      printUsage(argv[0]);
      return 0;
   }

   setTDRStyle();

   TString basePath = argc > 1 ? argv[1] : ".";
   TString tag = argc > 2 ? argv[2] : "HIG25003_2018";
   float lumi = argc > 3 ? std::atof(argv[3]) : 59.74;
   TString dataSample = argc > 4 ? argv[4] : "AllData";
   TString wzSample = argc > 5 ? argv[5] : "WZTo3LNu";
   TString zzSample = argc > 6 ? argv[6] : "ZZTo4l";
   TString ttbarSample = argc > 7 ? argv[7] : "TTTo2L2Nu";
   TString dySample = argc > 8 ? argv[8] : "DYJetsToLL_M50";
   if (argc == 10 || argc > 11) {
      printUsage(argv[0]);
      return 2;
   }
   const bool diagnosticFit = argc == 11;
   const double fitMin = diagnosticFit ? std::atof(argv[9]) : 70.;
   const double fitMax = diagnosticFit ? std::atof(argv[10]) : 770.;
   if (!std::isfinite(lumi) || lumi <= 0. || !std::isfinite(fitMin) || !std::isfinite(fitMax) || fitMin < 70. || fitMax <= fitMin) return 2;

   TString Data = makeInputPath(basePath, dataSample);
   TString WZ = makeInputPath(basePath, wzSample);
   TString ZZ = makeInputPath(basePath, zzSample);
   TString ttbar = makeInputPath(basePath, ttbarSample);
   TString DY = makeInputPath(basePath, dySample);

   bool inputsOk = true;
   inputsOk &= requireInput("data", Data);
   inputsOk &= requireInput("WZ", WZ);
   inputsOk &= requireInput("ZZ", ZZ);
   inputsOk &= requireInput("ttbar", ttbar);
   inputsOk &= requireInput("DY", DY);
   if (!inputsOk)
   {
      printUsage(argv[0]);
      return 2;
   }

   bool SubtractWZ = true;
   const char* requestedProfile = std::getenv("HIG25003_FR_PROFILE");
   const TString profile = requestedProfile ? requestedProfile : "legacy_fine_clip_v1";
   if (profile != "legacy_fine_clip_v1" && profile != "aggregate_signed_adaptive_v1") {
      std::cerr << "[ERROR] Unknown HIG25003_FR_PROFILE" << std::endl;
      return 2;
   }
   const bool aggregateFR = profile == "aggregate_signed_adaptive_v1";
   bool Remove_NegBins_FR = !aggregateFR;
   bool Remove_NegBins_ZX = false;
   float pT_bins[] = {5, 7, 10, 20, 30, 40, 50, 80};

   TString plotDir = "Plots_OS_";
   plotDir += tag;
   TString dataMCFile = "DataMC_OS_";
   dataMCFile += tag;
   dataMCFile += ".root";
   TString histosFile = "Histos_OS_";
   histosFile += tag;
   histosFile += ".root";
   TString fakeRatesFile = "FakeRates_OS_";
   fakeRatesFile += tag;
   fakeRatesFile += ".root";
   TString zxHistosFile = "ZXHistos_OS_";
   zxHistosFile += tag;
   zxHistosFile += ".root";
   gSystem->mkdir(plotDir, kTRUE);

   OSmethod *os = new OSmethod();
   os->SetLumi(lumi);
   os->SetFitRange(fitMin, fitMax);

   os->FillDataMCPlots(Data);
   os->FillDataMCPlots(WZ);
   os->FillDataMCPlots(ZZ);
   os->FillDataMCPlots(ttbar);
   os->FillDataMCPlots(DY);
   os->SaveDataMCHistos(dataMCFile);

   os->FillFRHistos(Data);
   os->FillFRHistos(WZ);
   os->SaveFRHistos(histosFile, SubtractWZ, Remove_NegBins_FR);

   os->GetFRHistos(histosFile);
   os->Set_pT_binning(8, pT_bins);
   if (aggregateFR) os->ProduceAggregateFakeRates(fakeRatesFile);
   else os->ProduceFakeRates(fakeRatesFile);

   os->MakeHistogramsZX(Data, fakeRatesFile);
   os->MakeZXMCContribution(ZZ, fakeRatesFile);
   os->SaveZXHistos(zxHistosFile, Remove_NegBins_ZX);

   os->GetZXHistos(zxHistosFile);
   os->PrintZXYields();
   os->GetDataMCHistos(dataMCFile);
   os->PlotDataMC("M4l", plotDir);
   os->PlotDataMC_2P2F("M4l", plotDir);
   os->PlotDataMC_3P1F("M4l", plotDir);

   os->GetZXHistos(zxHistosFile);
   os->PlotZXContributions(plotDir);
   if (diagnosticFit) os->FitZX(plotDir);

   delete os;
   return 0;
}
