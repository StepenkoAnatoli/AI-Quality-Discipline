import unittest
if __package__:
    from .skill_pairs import score
else:
    from skill_pairs import score


class Paired(unittest.TestCase):
    def test_effects(self):
        rows=[dict(id=i,model="fixture",expected=i==1,arm=arm,active=arm!="control",
                   passed=(i==1)==(arm=="combined")) for i in [1,2]
              for arm in ("control","single","combined")]
        self.assertEqual(score(rows)["combined"],dict(n=2,gains=1,losses=1,passed=1,missed=0,needless=1))
        for bad in ([],rows[:-1],rows+rows,[dict(rows[0],active=True)]+rows[1:]):
            with self.assertRaises(ValueError):
                score(bad)
