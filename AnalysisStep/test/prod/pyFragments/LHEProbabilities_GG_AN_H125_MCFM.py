import os

_GG_COMMON = "hmass:125 hwidth:0.00407 Cluster:NoInitialQ isGen:1"
_GG_SM = "kappa_top=1,0;kappa_bot=1,0;ghz1=1,0"
_GG_NATIVE_PROCESS, _GG_NATIVE_COUPLINGS = {
    "SIG": ("HSMHiggs", "kappa_top=1,0;kappa_bot=1,0;ghz1=0.9885296538,0"),
    "BSI": ("bkgZZ_SMHiggs", _GG_SM),
    "BKG": ("bkgZZ", ""),
}[HIG25003_GG_NATIVE]


def _gg_mcfm(name, process_name, production, couplings="", options="Options:DivideP=SampleHypothesisMCFM", common=_GG_COMMON):
    parts = ["Name:" + name, "Process:" + process_name, "Production:" + production, "MatrixElement:MCFM"]
    if couplings:
        parts.append("Couplings:" + couplings)
    parts.extend((options, common))
    return " ".join(parts)


_GG_STANDARD_PROBS = cms.vstring(
    _gg_mcfm("SampleHypothesisMCFM Alias:<Name>", _GG_NATIVE_PROCESS, "ZZGG", _GG_NATIVE_COUPLINGS, "NoBranch:1"),
    _gg_mcfm("GG_SIG_kappaTopBot_1_ghz1_1_MCFM", "HSMHiggs", "ZZGG", _GG_SM),
    _gg_mcfm("GG_BKG_MCFM", "bkgZZ", "ZZGG"),
    _gg_mcfm("QQB_BKG_MCFM", "bkgZZ", "ZZQQB", common="Cluster:NoInitialG isGen:1"),
    _gg_mcfm("GG_BSI_kappaTopBot_1_ghz1_1_MCFM", "bkgZZ_SMHiggs", "ZZGG", _GG_SM),
)
_GG_TREE_NAMES = ("ZZTree", "CRZLLTree", "ZZTreelooseEle", "CRZLLTreelooseEle", "CRZLLTreeZ1RSE", "ZZTreetle", "CRZLLTreetle")
for _name in _GG_TREE_NAMES:
    if hasattr(process, _name):
        _tree = getattr(process, _name)
        if any("Name:SampleHypothesisMCFM " in item or "Name:GG_KL_" in item or "Name:GG_AN_" in item
               for item in _tree.lheProbabilities):
            raise ValueError("Do not mix or reload gg LHE model fragments in " + _name)

for _name in _GG_TREE_NAMES:
    if hasattr(process, _name):
        _tree = getattr(process, _name)
        _tree.lheProbabilities.extend(_GG_STANDARD_PROBS)
        if _name == "ZZTree" and _tree.skipEmptyEvents:
            _tree.failedTreeLevel = max(_tree.failedTreeLevel.value(), LHEFailedTree)

execfile(os.path.join(os.environ["CMSSW_BASE"], "src/ZZAnalysis/AnalysisStep/test/prod/pyFragments/LHEProbabilities_GG_AN_Closure.py"))
execfile(os.path.join(os.environ["CMSSW_BASE"], "src/ZZAnalysis/AnalysisStep/test/prod/pyFragments/LHEProbabilities_GG_AN_TenComponents.py"))
