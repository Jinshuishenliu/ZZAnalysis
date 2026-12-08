# HIG-25-003 kappa-lambda / c6 setup for JJEW continuum background samples.
# The denominator is the native JJEW background hypothesis.

_EW_COMMON = "hmass:125 hwidth:0.00407 Cluster:BestLOAssociatedVBF isGen:1"
_EW_SM = "ghz1=1,0"
_EW_NO_HZZ = "ghz1=0,0"

# tsculac/JHUGenMELA split:
# production: t4,t5,w3; propagation: t1,w1; decay: t2,t3,w2;
# width: t6,t7,w4,w5. Width terms stay off for fixed-width templates.
_C6_LINEAR = "c6=1;t1_c6=0;t2_c6=1;t3_c6=1;t4_c6=1;t5_c6=1;t6_c6=0;t7_c6=0;w1_c6=0;w2_c6=1;w3_c6=1;w4_c6=0;w5_c6=0"
_C6_PROP = "c6=1;t1_c6=1;t2_c6=0;t3_c6=0;t4_c6=0;t5_c6=0;t6_c6=0;t7_c6=0;w1_c6=1;w2_c6=0;w3_c6=0;w4_c6=0;w5_c6=0"
_C6_FULL = "c6=1;t1_c6=1;t2_c6=1;t3_c6=1;t4_c6=1;t5_c6=1;t6_c6=0;t7_c6=0;w1_c6=1;w2_c6=1;w3_c6=1;w4_c6=0;w5_c6=0"


def _join_couplings(*items):
    return ";".join([item for item in items if item])


def _mcfm(name, process, production, couplings="", options="Options:DivideP=SampleHypothesisMCFM", common=_EW_COMMON):
    parts = [
        "Name:%s" % name,
        "Process:%s" % process,
        "Production:%s" % production,
        "MatrixElement:MCFM",
    ]
    if couplings:
        parts.append("Couplings:%s" % couplings)
    if options:
        parts.append(options)
    parts.append(common)
    return " ".join(parts)


LHE_Probabilities_MCFM = [
   _mcfm("SampleHypothesisMCFM Alias:<Name>", "bkgZZ", "JJEW", "", "NoBranch:1"),

   # Standard probabilities used for the HIG-25-003-like observables.
   _mcfm("JJEW_SIG_ghv1_1_MCFM", "HSMHiggs", "JJEW", _EW_SM),
   _mcfm("JJEW_BKG_MCFM", "bkgZZ", "JJEW"),
   _mcfm("JJQCD_BKG_MCFM", "bkgZZ", "JJQCD", "", "Options:DivideP=SampleHypothesisMCFM", "Cluster:CommonLast isGen:1"),
   _mcfm("JJEW_BSI_ghv1_1_MCFM", "bkgZZ_SMHiggs", "JJEW", _EW_SM),

   # Positive-template basis. For EW production, keep the same c6 split used
   # above; if a later model keeps a separate deltaZH term, add it to TP/TLP.
   _mcfm("JJEW_KL_T0_MCFM", "bkgZZ_SMHiggs", "JJEW", _EW_SM),
   _mcfm("JJEW_KL_TL_MCFM", "bkgZZ_SMHiggs", "JJEW", _join_couplings(_EW_SM, _C6_LINEAR)),
   _mcfm("JJEW_KL_TL2_MCFM", "HSMHiggs", "JJEW", _join_couplings(_EW_NO_HZZ, _C6_LINEAR)),
   _mcfm("JJEW_KL_TP_MCFM", "bkgZZ_SMHiggs", "JJEW", _join_couplings(_EW_SM, _C6_PROP)),
   _mcfm("JJEW_KL_TP2_MCFM", "HSMHiggs", "JJEW", _join_couplings(_EW_NO_HZZ, _C6_PROP)),
   _mcfm("JJEW_KL_TLP_MCFM", "bkgZZ_SMHiggs", "JJEW", _join_couplings(_EW_SM, _C6_FULL)),
]


theLHEProbabilities = []
theLHEProbabilities.extend(LHE_Probabilities_MCFM)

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
