#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成两份交付物：
- l1-naming-proposals.tsv：73 个未命中 KB 的 clin 列，逐列给出归类与建议落点
- unit-target.tsv：每个 canonical_id 的目标单位、可接受单位标签与换算因子（回填契约用）
分类 kind：alias_only（KB 有该 cid，只是别名缺失）/ kb_gap（KB 无此指标）/ derived（比率、派生，不该映射成绝对量）/
          non_lab_numeric（影像/临床测量，不是检验）/ non_lab_text（文本列，不参与对齐）/ needs_definition（语义需用户定）
"""
import csv
import os
import collections

OUT = os.getcwd()

M = {
    'AMH': ('lab.amh', 'alias_only', '抗苗勒管激素 AMH，KB 无 → 建议加 lab.amh（无参考区间）'),
    'amh': ('lab.amh', 'alias_only', '同上，大小写变体'),
    'CRP': ('lab.crp', 'kb_gap', 'C 反应蛋白，KB 只到 alias 未到 cid；mg/L'),
    'crp': ('lab.crp', 'kb_gap', '同 CRP（6 列）'),
    'crp_ng_ml': ('lab.crp', 'kb_gap', '列名写 ng/mL，实测值 0.6–12.8 属 mg/L 量级 → 列名单位与数值不符，回填按 mg/L'),
    'ESR': ('lab.esr', 'kb_gap', '血沉 mm/h'),
    'FSH': ('lab.fsh', 'kb_gap', 'IU/L'), 'fsh': ('lab.fsh', 'kb_gap', '同上'),
    'LH': ('lab.lh', 'kb_gap', 'IU/L'), 'lh': ('lab.lh', 'kb_gap', '同上'),
    'testosterone': ('lab.testosterone', 'kb_gap', '睾酮；注意单位 nmol/L vs ng/dL（×3.467）'),
    'TT': ('lab.tt', 'kb_gap', '凝血酶时间 s（OC/wky_OEM 17.1 s 语境）；KB 只有 PT/APTT/INR'),
    'TT(凝血酶时间）': ('lab.tt', 'kb_gap', '同上；列名带中文全角括号，D89 列名正则不允许 → 建议改 tt_s 或 tt'),
    'ferritin': ('lab.ferritin', 'kb_gap', '铁蛋白 μg/L'),
    'nse': ('lab.nse', 'kb_gap', '神经元特异烯醇化酶 ng/mL，肿瘤标志物'),
    'scc': ('lab.scc', 'kb_gap', 'SCC-Ag ng/mL'),
    'platelets': ('lab.plt', 'alias_only', 'KB 有 lab.plt，仅别名缺 platelets'),
    'neutrophils': ('lab.neutrophil', 'alias_only', 'KB 有 lab.neutrophil；注意与 NLR 区分'),
    'lymphocytes': ('lab.lymphocyte', 'alias_only', 'KB 有 lab.lymphocyte'),
    'pre_ddimer': ('lab.ddimer', 'kb_gap', 'D-二聚体（术前）；KB 04_gaps 里 ddimer 为 open，无区间'),
    'post_ddimer': ('lab.ddimer', 'kb_gap', 'D-二聚体（术后）；时点应进 period_month / timepoint 前缀，不应做成两列'),
    'urine_albumin': ('lab.urine_albumin', 'kb_gap', '尿白蛋白；标本=尿，与血清 alb 不同物，不能映射到 lab.alb'),
    '抗凝血酶活性': ('lab.antithrombin', 'kb_gap', 'AT-Ⅲ 活性 %；中文列名需归一（D89）'),
    'ghb': ('lab.hba1c', 'kb_gap', '糖化血红蛋白 %'),
    'hba1c': ('lab.hba1c', 'kb_gap', '同上（3 列）'),
    'total_bilirubin_umol_l': ('lab.tbil', 'alias_only', '列名已含单位 umol_l，别名缺（与 tb/tbil 同名不同形）'),
    'total_bilirubin_umol_l_b1': ('lab.tbil', 'alias_only', '同上；_b1 是块编号后缀，不是指标'),
    'bp_diastolic': ('cln.bp_diastolic', 'kb_gap', '舒张压 mmHg；KB 有 clinical 类但无 bp'),
    'last_time_m': ('cln.followup_months', 'kb_gap', '随访时长(月)；HZ 48 行，值 3/6/10/24'),
    'gastroepiploic': ('img.vein_diameter', 'non_lab_numeric', '胃网膜静脉（EGVB 门脉高压影像测量），不是检验'),
    'gastroepiploic1': ('img.vein_diameter', 'non_lab_numeric', '同上，_1 为序'),
    'gastroepiploic2': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'gastroepiploic_vein': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'short_gastric': ('img.vein_diameter', 'non_lab_numeric', '胃短静脉'),
    'short_gastric1': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'short_gastric2': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'short_gastric_2': ('img.vein_diameter', 'non_lab_numeric', '同上；_2 与 2 两种写法并存，需归一'),
    'short_gastric_vein': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'varices_gastroepiploicvein': ('img.varices', 'non_lab_numeric', '静脉曲张分级/有无（列名直译，取值待核）'),
    'varices_shortgastricvein': ('img.varices', 'non_lab_numeric', '同上'),
    'vg1_gastroepiploic': ('img.vein_diameter', 'non_lab_numeric', 'VG1/VG2 = 随访第 1/2 次影像；时点应进 period_month'),
    'vg1_short_gastric': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'vg2_gastroepiploic': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'vg2_short_gastric': ('img.vein_diameter', 'non_lab_numeric', '同上'),
    'alps': ('', 'needs_definition', '无量纲 1.1–1.7（CID/DMN、TBD），疑为左右或前后比值；KB 无定义，不得映射成 lab.alp'),
    'alpsT': ('', 'needs_definition', '同上，T 后缀含义未定'),
    'alps_L': ('', 'needs_definition', '同上，L 后缀疑为左/侧别'),
    'alps_LT': ('', 'needs_definition', '同上'),
    'alps_R': ('', 'needs_definition', '同上，R 后缀'),
    'alps_RT': ('', 'needs_definition', '同上'),
    'net_alp': ('', 'needs_definition', '0.76–1.05（MCI/SCD），量级像 NLR/PLR 一类比值，非 ALP；需定义'),
    'bone_metastasis_type': ('', 'non_lab_text', '骨转移类型，文本枚举'),
    'past_history': ('', 'non_lab_text', '既往史文本'),
    'worker_exam__past_history': ('', 'non_lab_text', '职业体检既往史文本；列名含双下划线'),
    '凝血': ('', 'non_lab_text', '整句凝血结论（文本），值应拆进 pt/aptt/inr 或进 *_val 派生句'),
    '凝血功能': ('', 'non_lab_text', '同上'),
}


def main():
    gaps = list(csv.DictReader(open(os.path.join(OUT, 'naming-gaps.tsv'), encoding='utf-8-sig'), delimiter='\t'))
    rows = []
    miss = collections.Counter()
    for g in gaps:
        cid, kind, note = M.get(g['column'], ('', 'unclassified', ''))
        if not cid and kind == 'unclassified':
            miss[g['column']] += 1
        rows.append(dict(family=g['family'], slug=g['slug'], column=g['column'], n_values=g['n_values'],
                         shape=g['shape'], numeric_ratio=g['numeric_ratio'],
                         proposed_canonical_id=cid, kind=kind, note=note))
    rows.sort(key=lambda r: (r['kind'], r['proposed_canonical_id'], r['column']))
    with open(os.path.join(OUT, 'l1-naming-proposals.tsv'), 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), delimiter='\t')
        w.writeheader()
        w.writerows(rows)
    print('proposals', len(rows), collections.Counter(r['kind'] for r in rows))
    if miss:
        print('UNCLASSIFIED:', dict(miss))

    # 单位目标表
    rules = collections.defaultdict(list)
    for r in csv.DictReader(open(os.path.join(OUT, 'unit-rules.tsv'), encoding='utf-8-sig'), delimiter='\t'):
        rules[r['canonical_id']].append(r)
    out = []
    for cid, rs in sorted(rules.items()):
        si = [r['unit_label'] for r in rs if r['factor_to_si'] in ('1', '1.0')]
        labels = '; '.join('%s×%s' % (r['unit_label'], r['factor_to_si']) for r in rs)
        assay = [r['unit_label'] for r in rs if r['factor_to_si'] == 'needs_assay']
        out.append(dict(canonical_id=cid, si_unit=si[0] if si else '',
                        accepted_units=labels, no_auto_convert='; '.join(assay),
                        n_labels=len(rs)))
    with open(os.path.join(OUT, 'unit-target.tsv'), 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()), delimiter='\t')
        w.writeheader()
        w.writerows(out)
    print('unit-target', len(out))


if __name__ == '__main__':
    main()
