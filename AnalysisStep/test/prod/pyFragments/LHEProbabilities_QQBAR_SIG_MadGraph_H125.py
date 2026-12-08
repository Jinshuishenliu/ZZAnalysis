# HIG-25-003 simplified LHE probabilities for light-Yukawa qqbar -> H -> ZZ samples.
# These MadGraph samples are not part of the gg/EW kappa-lambda MCFM template basis.
# Use the native MadGraph qqbar Higgs ME as the denominator and keep only the
# standard qqbar signal/background/interference probabilities needed by the analysis.

_QQBAR_CLUSTER = "Cluster:NoInitialG isGen:1"
_HIGGS_MASS = "hmass:125 hwidth:0.00407"
_SM_HZZ = "ghz1=1,0"


def _prob(name, process, matrix_element, couplings="", options="Options:DivideP=SampleHypothesisMadGraph", higgs=True):
    parts = [
        "Name:%s" % name,
        "Process:%s" % process,
        "Production:ZZQQB",
        "MatrixElement:%s" % matrix_element,
    ]
    if couplings:
        parts.append("Couplings:%s" % couplings)
    if options:
        parts.append(options)
    if higgs:
        parts.append(_HIGGS_MASS)
    parts.append(_QQBAR_CLUSTER)
    return " ".join(parts)


LHE_Probabilities_QQBAR_MadGraph = [
   _prob(
      "SampleHypothesisMadGraph Alias:<Name>",
      "HSMHiggs",
      "MADGRAPH",
      _SM_HZZ,
      "NoBranch:1",
   ),

   _prob("QQBAR_SIG_ghz1_1_MadGraph", "HSMHiggs", "MADGRAPH", _SM_HZZ),
   _prob("QQBAR_BSI_ghz1_1_MadGraph", "bkgZZ_SMHiggs", "MADGRAPH", _SM_HZZ),
   _prob("QQBAR_BKG_MadGraph", "bkgZZ", "MADGRAPH", "", higgs=False),

   # Keep the standard MCFM qqbar background branch available for common
   # HZZ discriminant code, normalized to the MadGraph native denominator.
   _prob("QQB_BKG_MCFM", "bkgZZ", "MCFM", "", higgs=False),
]


theLHEProbabilities = []
theLHEProbabilities.extend(LHE_Probabilities_QQBAR_MadGraph)

for name in (
             "ZZTree",
             "CRZLLTree",
             "ZZTreelooseEle",
             "CRZLLTreelooseEle",
             "CRZLLTreeZ1RSE",
             "ZZTreetle",
             "CRZLLTreetle",
            ):
    if hasattr(process, name):
        tree = getattr(process, name)
        tree.lheProbabilities.extend(theLHEProbabilities)
        if name == "ZZTree" and tree.skipEmptyEvents:
            tree.failedTreeLevel = max(tree.failedTreeLevel.value(), LHEFailedTree)
