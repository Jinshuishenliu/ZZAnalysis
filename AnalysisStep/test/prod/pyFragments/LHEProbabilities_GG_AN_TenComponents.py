_AN_TEN_COMPONENT_PROBS = cms.vstring(*[
    probability.replace("Name:GG_AN_", "Name:GG_AN_MU_SIG_").replace("Process:bkgZZ_SMHiggs", "Process:HSMHiggs")
    for probability in _AN_TEMPLATE_PROBS if "Name:GG_AN_DIRECT_" not in probability
])
_AN_TEN_COMPONENT_PROBS.append("Name:GG_AN_MU_BKG_MCFM Process:bkgZZ Production:ZZGG MatrixElement:MCFM " + _AN_COMMON)
for _name in _GG_TREE_NAMES:
    if hasattr(process, _name):
        _tree = getattr(process, _name)
        if any("Name:GG_AN_MU_" in item for item in _tree.lheProbabilities):
            raise ValueError("Duplicate ten-component production inputs")
        _tree.lheProbabilities.extend(_AN_TEN_COMPONENT_PROBS)
