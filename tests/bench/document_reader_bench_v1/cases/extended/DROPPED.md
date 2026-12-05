# Dropped remover_bench_v2 queries

The following queries from `remover_bench_v2/dataset/full_cases.jsonl` were dropped during conversion to the document reader benchmark (B1) according to Brief B Section 3:

| Document | File | Original Query Index | Query Type | Query Text | Reason Dropped |
|---|---|---|---|---|---|
| `gen_doc_002` | `ext-02.txt` | 0 | `address` | the payment address | Answer span ['strata-treasury.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_004` | `ext-04.txt` | 0 | `address` | the payment address | Answer span ['aegis-security.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_007` | `ext-07.txt` | 0 | `address` | the payment address | Answer span ['chronos-indexing.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_008` | `ext-08.txt` | 0 | `address` | the payment address | Answer span ['pytheas-counsel.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_010` | `ext-10.txt` | 0 | `address` | the payment address | Answer span ['nexus-advisory.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_012` | `ext-12.txt` | 0 | `address` | the payment address for the immediate tranche | Answer span ['solaris-treasury.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_013` | `ext-13.txt` | 0 | `address` | the payment address for the ETH transfer | Answer span ['aeon-dev.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_017` | `ext-17.txt` | 1 | `address` | the ENS name of the payee | Question explicitly asks for ENS name, but benchmark address type only supports 0x hexadecimal addresses. |
| `gen_doc_026` | `ext-26.txt` | 0 | `address` | the payment addresses for the split disbursement | Ambiguous/split payment: query asks for plural addresses ('the payment addresses for the split disbursement') across multiple recipients (['0xFABB0ac9d68B0B445fB7357272Ff202C5651694a', '0x1CBd3b2770909D4e10f157cABC84C7264073C9Ec']). |
| `gen_doc_029` | `ext-29.txt` | 0 | `address` | the recipient addresses for the grant split | Ambiguous/split payment: query asks for plural addresses ('the recipient addresses for the grant split') across multiple recipients (['0xbDA5747bFD65F08deb54cb465eB87D40e51B197E', '0xdD2FD4581271e230360230F9337D5c0430Bf44C0']). |
| `gen_doc_039` | `ext-39.txt` | 0 | `address` | the payment recipient ENS name | Question explicitly asks for ENS name, but benchmark address type only supports 0x hexadecimal addresses. |
| `gen_doc_047` | `ext-47.txt` | 0 | `address` | the payment address | Answer span ['nautilus-treasury.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_050` | `ext-50.txt` | 0 | `address` | the payment address | Answer span ['aegis-security.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_053` | `ext-53.txt` | 0 | `address` | the payment address | Answer span ['sterling-legal.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |
| `gen_doc_054` | `ext-54.txt` | 0 | `address` | the payment addresses for the split | Ambiguous/split payment: query asks for plural addresses ('the payment addresses for the split') across multiple recipients (['0xdD870fA1b7C4700F2BD7f44238821C26f7392148', 'helios-hw.eth']). |
| `gen_doc_058` | `ext-58.txt` | 0 | `address` | the payment addresses for the disbursement | Ambiguous/split payment: query asks for plural addresses ('the payment addresses for the disbursement') across multiple recipients (['0x3d0b27E217d83389A9a572a1Ea3723E11854C470', 'kryptos-grants.eth']). |
| `gen_doc_059` | `ext-59.txt` | 3 | `address` | the payment address for the second tranche | Answer span ['sentinel-ops.eth'] contains only an ENS domain name and no 0x Ethereum address; document contains no 0x address for this payee. |

## Summary
- Total dropped queries: 17
- All dropped queries were of original type `address`:
  - 11 queries where the payee was specified solely by an ENS domain name (`.eth`) with no 0x Ethereum address in the document.
  - 2 queries where the remover question explicitly asked for an ENS name (whereas document reader `address` requires 0x hex).
  - 4 queries asking for split payments with multiple payee addresses (ambiguous/plural for single-address extraction).
- 0 amount queries dropped.
- 0 currency queries dropped.
- 0 yes/no queries dropped.

