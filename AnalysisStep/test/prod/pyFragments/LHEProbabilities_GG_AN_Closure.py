_AN_COMMON = "Options:DivideP=SampleHypothesisMCFM hmass:125 isGen:1 hwidth:0.00407 Cluster:NoInitialQ"
_AN_SM = "kappa_top=1,0;kappa_bot=1,0;ghz1=1,0"
_AN_NO_HZZ = "kappa_top=1,0;kappa_bot=1,0;ghz1=0,0"
_AN_L = "t1_c6=0;t2_c6=1;t3_c6=1;t4_c6=0;t5_c6=1;t6_c6=0;t7_c6=0;w1_c6=0;w2_c6=0;w3_c6=0;w4_c6=0;w5_c6=0"
_AN_F = "t1_c6=0;t2_c6=1;t3_c6=0;t4_c6=0;t5_c6=0;t6_c6=0;t7_c6=0;w1_c6=0;w2_c6=0;w3_c6=0;w4_c6=0;w5_c6=0"
_AN_QF = "t1_c6=1;t2_c6=1;t3_c6=0;t4_c6=1;t5_c6=0;t6_c6=0;t7_c6=0;w1_c6=1;w2_c6=1;w3_c6=1;w4_c6=0;w5_c6=0"
_AN_Q2F = "t1_c6=1;t2_c6=2;t3_c6=0;t4_c6=1;t5_c6=0;t6_c6=0;t7_c6=0;w1_c6=1;w2_c6=0.5;w3_c6=1;w4_c6=0;w5_c6=0"
_AN_FULL = "t1_c6=1;t2_c6=1;t3_c6=1;t4_c6=1;t5_c6=1;t6_c6=0;t7_c6=0;w1_c6=1;w2_c6=1;w3_c6=1;w4_c6=0;w5_c6=0"

def _an_join(*items):
    return ";".join([item for item in items if item])

def _an_mcfm(name, process_name, couplings):
    return (
        "Name:%s Process:%s Production:ZZGG MatrixElement:MCFM Couplings:%s %s"
        % (name, process_name, couplings, _AN_COMMON)
    )

_AN_TEMPLATE_PROBS = cms.vstring(
    _an_mcfm("GG_AN_T0_MCFM", "bkgZZ_SMHiggs", _AN_SM),
    _an_mcfm("GG_AN_TL_MCFM", "bkgZZ_SMHiggs", _an_join(_AN_SM, "c6=1", _AN_L)),
    _an_mcfm("GG_AN_TL2_MCFM", "HSMHiggs", _an_join(_AN_NO_HZZ, "c6=1", _AN_L)),
    _an_mcfm("GG_AN_F2_MCFM", "HSMHiggs", _an_join(_AN_NO_HZZ, "c6=1", _AN_F)),
    _an_mcfm("GG_AN_QF2_MCFM", "HSMHiggs", _an_join(_AN_NO_HZZ, "c6=1", _AN_QF)),
    _an_mcfm("GG_AN_Q2F2_MCFM", "HSMHiggs", _an_join(_AN_NO_HZZ, "c6=1", _AN_Q2F)),
    _an_mcfm("GG_AN_A0QF_MCFM", "bkgZZ_SMHiggs", _an_join(_AN_SM, "c6=1", _AN_QF)),
    _an_mcfm("GG_AN_A0Q2F_MCFM", "bkgZZ_SMHiggs", _an_join(_AN_SM, "c6=1", _AN_Q2F)),
    _an_mcfm("GG_AN_TLQ_MCFM", "bkgZZ_SMHiggs", _an_join(_AN_SM, "c6=1", _AN_FULL)),
)

for _kappa in (0, 1, 2, 8, 14, 18, 25, 30):
    _AN_TEMPLATE_PROBS.append(
        _an_mcfm(
            "GG_AN_DIRECT_c6_%d_MCFM" % _kappa,
            "bkgZZ_SMHiggs",
            _an_join(_AN_SM, "c6=%d" % _kappa, _AN_FULL),
        )
    )

for _name in ("ZZTree", "CRZLLTree", "ZZTreelooseEle", "CRZLLTreelooseEle", "CRZLLTreeZ1RSE", "ZZTreetle", "CRZLLTreetle"):
    if hasattr(process, _name):
        _existing = getattr(process, _name).lheProbabilities
        if not any("Name:SampleHypothesisMCFM " in item and "Alias:<Name>" in item for item in _existing):
            raise ValueError("GG_AN requires a sample-native denominator in " + _name)
        if any("Name:GG_AN_" in item or "Name:GG_KL_" in item for item in _existing):
            raise ValueError("Do not mix or reload gg LHE model fragments in " + _name)

for _name in ("ZZTree", "CRZLLTree", "ZZTreelooseEle", "CRZLLTreelooseEle", "CRZLLTreeZ1RSE", "ZZTreetle", "CRZLLTreetle"):
    if hasattr(process, _name):
        getattr(process, _name).lheProbabilities.extend(_AN_TEMPLATE_PROBS)
