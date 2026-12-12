"""
Asset-binding tests: evidence about another chain or subject must never set VERIFIED or FLAGGED.

Runs against the mock SDK in mock_genlayer.py (not a real network).
  python3 -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mock_genlayer as mg  # noqa: E402
from mock_genlayer import ENV, Address  # noqa: E402

OWNER = Address("0x" + "11" * 20)
USER = Address("0x" + "22" * 20)
COLLECTOR = Address("0x" + "33" * 20)
SUBJ_A = "0x" + "a1" * 20
SUBJ_B = "0x" + "b2" * 20
SOL = "So11111111111111111111111111111111111111112"
URL = "https://audits.example.com/report"
QUOTE = "Audit report published by Example Audits."


def load_contract():
    path = os.path.join(HERE, "..", "contracts", "trustsentinel.py")
    spec = importlib.util.spec_from_file_location("ts_asset_binding", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def page(text):
    return (200, ("<html><body><p>" + text + "</p></body></html>").encode())


def llm_found(value="true", quote=QUOTE):
    return lambda prompt: json.dumps({"found": True, "value": value, "quote": quote})


class Base(unittest.TestCase):
    def setUp(self):
        ENV.__init__()
        self.m = load_contract()
        ENV.sender = OWNER
        self.ts = self.m.TrustSentinel()
        self.ts.set_domain("example.com", True, True)
        ENV.llm = llm_found()
        self.nonce = 0

    def claim(self, chain="ethereum", subject=SUBJ_A, ctype="audit_published"):
        ENV.sender = USER
        cid = self.ts.submit_claim(chain, subject, ctype, "A claim about this asset", URL, self.nonce)
        self.nonce += 1
        return cid

    def verify(self, cid, body):
        ENV.web[URL] = page(body)
        ENV.sender = USER
        self.ts.verify_claim(cid)
        return self.ts.get_claim(cid, 0)


class TestWebEvidenceBinding(Base):
    def test_matching_chain_and_subject_is_verified(self):
        c = self.verify(self.claim(), "Ethereum mainnet token " + SUBJ_A + ". " + QUOTE)
        self.assertEqual(c["status"], "VERIFIED")
        self.assertEqual(c["snippet"], QUOTE)

    def test_checksummed_address_in_page_still_binds(self):
        mixed = "0x" + "A1" * 20
        c = self.verify(self.claim(), "Ethereum token " + mixed + ". " + QUOTE)
        self.assertEqual(c["status"], "VERIFIED")

    def test_evidence_about_another_address_stays_unverified(self):
        c = self.verify(self.claim(), "Ethereum mainnet token " + SUBJ_B + ". " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")
        self.assertIn("asset_not_bound", c["indicators"])
        self.assertEqual(c["snippet"], "")

    def test_page_without_any_address_stays_unverified(self):
        c = self.verify(self.claim(), "Our project has had several audits. " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")
        self.assertIn("asset_not_bound", c["indicators"])

    def test_contradicting_evidence_about_another_asset_is_not_flagged(self):
        ENV.llm = llm_found(value="false", quote="Owner is not renounced yet.")
        cid = self.claim(ctype="ownership_renounced")
        c = self.verify(cid, "Ethereum token " + SUBJ_B + ". Owner is not renounced yet.")
        self.assertEqual(c["status"], "UNVERIFIED")
        self.assertNotEqual(c["status"], "FLAGGED")

    def test_same_address_on_another_chain_stays_unverified(self):
        c = self.verify(self.claim(chain="ethereum"), "BSC token " + SUBJ_A + " on BscScan. " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")
        self.assertIn("asset_not_bound", c["indicators"])

    def test_page_naming_two_chains_is_ambiguous(self):
        c = self.verify(self.claim(), "Ethereum and BSC token " + SUBJ_A + ". " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")

    def test_page_that_never_names_the_chain_stays_unverified(self):
        c = self.verify(self.claim(), "Token " + SUBJ_A + ". " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")

    def test_address_far_from_the_quote_stays_unverified(self):
        filler = " lorem ipsum" * 120
        c = self.verify(self.claim(), "Ethereum token " + SUBJ_A + "." + filler + " " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")

    def test_longer_hex_string_is_not_a_match(self):
        c = self.verify(self.claim(), "Ethereum token " + SUBJ_A + "ff. " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")

    def test_solana_subject_is_case_sensitive(self):
        cid = self.claim(chain="solana", subject=SOL)
        c = self.verify(cid, "Solana token " + SOL.lower() + ". " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")

    def test_solana_exact_subject_is_verified(self):
        cid = self.claim(chain="solana", subject=SOL)
        c = self.verify(cid, "Solana token " + SOL + ". " + QUOTE)
        self.assertEqual(c["status"], "VERIFIED")

    def test_forged_leader_claiming_bound_is_rejected_by_validators(self):
        cid = self.claim()
        ENV.web[URL] = page("Ethereum token " + SUBJ_B + ". " + QUOTE)
        ENV.malicious_leader = lambda: {"fetch_ok": True, "error": "", "fact_value": "true",
                                        "grounded": True, "snippet": QUOTE, "bound": True}
        ENV.sender = USER
        with self.assertRaises(mg.ConsensusFailure):
            self.ts.verify_claim(cid)
        self.assertEqual(self.ts.get_claim(cid, 0)["status"], "UNVERIFIED")

    def test_later_unbound_evidence_replaces_a_verified_verdict(self):
        cid = self.claim()
        c = self.verify(cid, "Ethereum token " + SUBJ_A + ". " + QUOTE)
        self.assertEqual(c["status"], "VERIFIED")
        # later the page is replaced by evidence about another asset: the verdict must not stay VERIFIED
        self.ts.__dict__["claims"][1].last_check = 0
        c = self.verify(cid, "Ethereum token " + SUBJ_B + ". " + QUOTE)
        self.assertEqual(c["status"], "UNVERIFIED")


class TestNearbyOtherAddress(Base):
    # A quote that sits next to another asset's address must not bind to the claim's subject.
    FILLER = " lorem ipsum" * 120

    def test_quote_beside_both_addresses_is_unverified_for_either_claim(self):
        body = "Ethereum token " + SUBJ_A + ". Ethereum token " + SUBJ_B + ": " + QUOTE
        self.assertEqual(self.verify(self.claim(subject=SUBJ_A), body)["status"], "UNVERIFIED")
        ENV.web.clear()
        self.assertEqual(self.verify(self.claim(subject=SUBJ_B), body)["status"], "UNVERIFIED")

    def test_quote_about_another_address_just_before_the_subject(self):
        body = "Ethereum token " + SUBJ_B + " " + QUOTE + " Notes for Ethereum token " + SUBJ_A + ": none."
        c = self.verify(self.claim(subject=SUBJ_A), body)
        self.assertEqual(c["status"], "UNVERIFIED")
        self.assertIn("asset_not_bound", c["indicators"])

    def test_other_address_after_the_quote_also_blocks(self):
        body = "Ethereum token " + SUBJ_A + ". " + QUOTE + " Also Ethereum token " + SUBJ_B + "."
        self.assertEqual(self.verify(self.claim(), body)["status"], "UNVERIFIED")

    def test_other_address_far_from_the_quote_is_allowed(self):
        body = "Ethereum token " + SUBJ_B + "." + self.FILLER + " Ethereum token " + SUBJ_A + ". " + QUOTE
        self.assertEqual(self.verify(self.claim(), body)["status"], "VERIFIED")

    def test_abbreviated_other_address_blocks(self):
        for short in ("0xb2b2\u2026b2b2", "0xb2b2...b2b2"):
            ENV.web.clear()
            body = "Ethereum token " + SUBJ_A + ". Compare " + short + ". " + QUOTE
            cid = self.claim(subject="0x" + "a1" * 19 + "%02x" % (len(short) % 200))
            body = body.replace(SUBJ_A, "0x" + "a1" * 19 + "%02x" % (len(short) % 200))
            self.assertEqual(self.verify(cid, body)["status"], "UNVERIFIED")

    def test_solana_address_beside_an_evm_claim_blocks(self):
        body = "Ethereum token " + SUBJ_A + ". Solana token " + SOL + ". " + QUOTE
        self.assertEqual(self.verify(self.claim(), body)["status"], "UNVERIFIED")

    def test_repeated_quote_near_another_address_is_ambiguous(self):
        body = ("Ethereum token " + SUBJ_A + ". " + QUOTE + self.FILLER +
                " Ethereum token " + SUBJ_B + ". " + QUOTE)
        self.assertEqual(self.verify(self.claim(), body)["status"], "UNVERIFIED")

    def test_repeated_quote_with_an_unanchored_copy_is_unverified(self):
        body = "Ethereum token " + SUBJ_A + ". " + QUOTE + self.FILLER + " " + QUOTE
        self.assertEqual(self.verify(self.claim(), body)["status"], "UNVERIFIED")

    def test_subject_repeated_near_the_quote_is_fine(self):
        body = "Ethereum token " + SUBJ_A + ". " + QUOTE + " Again " + SUBJ_A + " on Ethereum."
        self.assertEqual(self.verify(self.claim(), body)["status"], "VERIFIED")

    def test_contradicting_quote_beside_another_address_is_not_flagged(self):
        ENV.llm = llm_found(value="false", quote="Owner is not renounced yet.")
        cid = self.claim(ctype="ownership_renounced")
        body = "Ethereum token " + SUBJ_A + ". Ethereum token " + SUBJ_B + ": Owner is not renounced yet."
        c = self.verify(cid, body)
        self.assertEqual(c["status"], "UNVERIFIED")


class TestAttestedEvidenceBinding(Base):
    def attest(self, cid, facts, sender=COLLECTOR):
        ENV.sender = OWNER
        self.ts.set_collector(COLLECTOR, True)
        ENV.sender = sender
        return self.ts.submit_attested_evidence(cid, json.dumps(facts), URL, int(time.time()) + 2)

    def good(self, **over):
        f = {"chain": "ethereum", "subject": SUBJ_A, "audit_report_found": True}
        f.update(over)
        return f

    def test_matching_attestation_cannot_set_verified(self):
        cid = self.claim()
        out = self.attest(cid, self.good())
        self.assertEqual(out, "UNVERIFIED")
        c = self.ts.get_claim(cid, 0)
        self.assertEqual(c["status"], "UNVERIFIED")
        self.assertEqual(c["provenance"], "none")
        actions = [h["action"] for h in self.ts.get_history(cid, 10)]
        self.assertIn("attested_evidence_noted", actions)

    def test_attestation_cannot_flag(self):
        cid = self.claim()
        self.attest(cid, self.good(audit_report_found=False))
        self.assertEqual(self.ts.get_claim(cid, 0)["status"], "UNVERIFIED")

    def test_attestation_cannot_change_an_existing_verdict(self):
        cid = self.claim()
        self.verify(cid, "Ethereum token " + SUBJ_A + ". " + QUOTE)
        self.attest(cid, self.good(audit_report_found=False))
        self.assertEqual(self.ts.get_claim(cid, 0)["status"], "VERIFIED")

    def test_attestation_for_another_subject_is_rejected(self):
        cid = self.claim()
        with self.assertRaises(mg.UserError) as cx:
            self.attest(cid, self.good(subject=SUBJ_B))
        self.assertIn("asset_mismatch", str(cx.exception))
        self.assertEqual(self.ts.get_claim(cid, 0)["status"], "UNVERIFIED")

    def test_attestation_for_another_chain_is_rejected(self):
        cid = self.claim()
        with self.assertRaises(mg.UserError) as cx:
            self.attest(cid, self.good(chain="bsc"))
        self.assertIn("asset_mismatch", str(cx.exception))

    def test_attestation_without_chain_and_subject_is_rejected(self):
        cid = self.claim()
        with self.assertRaises(mg.UserError) as cx:
            self.attest(cid, {"audit_report_found": True})
        self.assertIn("asset_mismatch", str(cx.exception))

    def test_attestation_with_malformed_subject_is_rejected(self):
        cid = self.claim()
        with self.assertRaises(mg.UserError) as cx:
            self.attest(cid, self.good(subject="0x1234"))
        self.assertIn("asset_mismatch", str(cx.exception))

    def test_non_collector_still_rejected(self):
        cid = self.claim()
        with self.assertRaises(mg.UserError) as cx:
            self.attest(cid, self.good(), sender=USER)
        self.assertIn("not_collector", str(cx.exception))


if __name__ == "__main__":
    unittest.main()
