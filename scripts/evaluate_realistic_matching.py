"""Realistic end-to-end ranking benchmark: broad multi-skill personas, graded labels.

The authored fixture cases (tests/fixtures/matching/cases.json) are narrow and
already saturate at precision 1.0, so they cannot show score compression or
tie-breaking problems. These personas resemble real resumes: many skills,
modern tool names with versions, a free-text objective, and optionally no
confirmed preferred roles or locations. Relevance is authored per category
before ranking (2 = target role family, 1 = adjacent family, 0 = other).

No keys, network or private data. Synthetic/mock jobs only; proxy labels do
not establish real-world suitability.
"""
import argparse
from contextlib import redirect_stdout
import io
import json
import math
from pathlib import Path
from statistics import mean, pstdev
import time

from app.core.config import Settings
from app.flows.matching import CareerMatchingFlow
from app.providers.groq import GroqKeyManager
from app.providers.jobs import SeededJobProvider

EDU = [{'institution': 'Example University', 'qualification': 'B.Tech Computer Engineering', 'start_year': '2022', 'end_year': '2026'}]

PERSONAS = [
    {'id': 'ai_llm_engineer',
     'candidate': {'skills': ['Python', 'FastAPI', 'PyTorch', 'Hugging Face Transformers', 'PEFT', 'QLoRA', 'LangGraph', 'CrewAI',
                              'OpenAI Agents SDK', 'Groq LLM API', 'Model Context Protocol (MCP)', 'spaCy', 'OpenCV', 'Docker', 'React 19', 'TypeScript', 'Git'],
                   'career_objective': 'AI engineer building LLM agents, retrieval pipelines and fine-tuned language models for real products.',
                   'projects': [{'name': 'Career agent', 'description': 'Multi-agent LLM system with tool calling, retrieval and evaluation of generated answers.', 'technologies': ['Python', 'LangGraph', 'FastAPI']},
                                {'name': 'Fine-tuning study', 'description': 'Fine-tuned a transformer language model with QLoRA and evaluated it with BERTScore.', 'technologies': ['PyTorch', 'PEFT']}],
                   'experience_level': 'graduate', 'education': EDU},
     'roles': ['AI Engineer', 'Generative AI Engineer', 'Machine Learning Engineer'],
     'relevance': {'generative_ai': 2, 'artificial_intelligence': 2, 'natural_language_processing': 2, 'machine_learning': 2, 'deep_learning': 2,
                   'computer_vision': 1, 'data_science': 1, 'research': 1, 'backend': 1}},
    {'id': 'python_backend',
     'candidate': {'skills': ['Python 3', 'Django', 'Django REST Framework', 'PostgreSQL 15', 'Redis', 'Celery', 'Docker', 'REST', 'Git', 'Linux', 'pytest'],
                   'career_objective': 'Backend developer who builds reliable APIs, background jobs and database-backed services.',
                   'projects': [{'name': 'Order service', 'description': 'REST API with Django, PostgreSQL and Celery workers; load tested and monitored.', 'technologies': ['Django', 'PostgreSQL', 'Celery']}],
                   'experience_level': 'graduate', 'education': EDU},
     'roles': ['Backend Developer'],
     'relevance': {'backend': 2, 'software_engineering': 1, 'full_stack': 1, 'platform_engineering': 1, 'database': 1}},
    {'id': 'frontend_react',
     'candidate': {'skills': ['React 18', 'TypeScript', 'Next.js', 'Tailwind CSS', 'HTML5', 'CSS3', 'JavaScript (ES6+)', 'Jest', 'Figma', 'Accessibility', 'Git'],
                   'career_objective': 'Frontend engineer crafting accessible, fast and well-tested web interfaces.',
                   'projects': [{'name': 'Design system', 'description': 'Accessible component library with React, Storybook and visual regression tests.', 'technologies': ['React', 'TypeScript']}],
                   'experience_level': 'student', 'education': EDU},
     'roles': ['Frontend Developer'],
     'relevance': {'frontend': 2, 'web': 2, 'full_stack': 1, 'ui_ux': 1}},
    {'id': 'data_analyst',
     'candidate': {'skills': ['SQL', 'Microsoft Excel', 'Power BI', 'Tableau', 'Python', 'Pandas', 'Statistics', 'Data visualization', 'A/B testing'],
                   'career_objective': 'Data analyst turning business data into dashboards, experiments and clear recommendations.',
                   'projects': [{'name': 'Sales dashboard', 'description': 'Power BI dashboard with SQL models tracking regional revenue and churn.', 'technologies': ['SQL', 'Power BI']}],
                   'experience_level': 'graduate', 'education': EDU},
     'roles': ['Data Analyst'],
     'relevance': {'data_analysis': 2, 'business_intelligence': 2, 'business_analysis': 1, 'data_science': 1}},
    {'id': 'devops_cloud',
     'candidate': {'skills': ['Linux', 'Bash', 'Docker', 'Kubernetes', 'Terraform', 'AWS', 'GitHub Actions', 'CI/CD', 'Prometheus', 'Python'],
                   'career_objective': 'DevOps engineer automating infrastructure, deployments and observability on the cloud.',
                   'projects': [{'name': 'Cluster platform', 'description': 'Provisioned Kubernetes on AWS with Terraform and automated deployments with GitHub Actions.', 'technologies': ['Terraform', 'Kubernetes']}],
                   'experience_level': 'graduate', 'education': EDU},
     'roles': ['DevOps Engineer', 'Cloud Engineer'],
     'relevance': {'devops': 2, 'cloud': 2, 'site_reliability': 2, 'platform_engineering': 2, 'systems': 1, 'networking': 1}},
    {'id': 'mobile_flutter',
     'candidate': {'skills': ['Flutter', 'Dart', 'Firebase', 'Kotlin', 'Android', 'REST APIs', 'Git'],
                   'career_objective': 'Mobile developer shipping cross-platform apps with clean state management.',
                   'projects': [{'name': 'Campus app', 'description': 'Flutter app with Firebase auth and offline sync used by students.', 'technologies': ['Flutter', 'Firebase']}],
                   'experience_level': 'student', 'education': EDU},
     'roles': ['Mobile Developer'],
     'relevance': {'mobile': 2, 'frontend': 1, 'full_stack': 1}},
]


def ndcg(gains, ideal, k=10):
    dcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(gains[:k]))
    best = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(sorted(ideal, reverse=True)[:k]))
    return dcg / best if best else 0


def run_case(persona, with_roles, settings, jobs, as_of):
    candidate = dict(persona['candidate'])
    if with_roles:
        candidate.update(preferred_roles=persona['roles'], preferred_locations=['Remote', 'Bengaluru'])
    payload = {'candidate': candidate, 'jobs': jobs, 'user_scope': 'synthetic-evaluation', 'minimum_score': 30, 'use_ai': False, 'as_of': as_of}
    started = time.perf_counter()
    with redirect_stdout(io.StringIO()):
        result = CareerMatchingFlow(payload, settings, None, GroqKeyManager((), 0), 123, time.monotonic() + 170).kickoff()
    rows = result['results']
    rel = persona['relevance']
    gains = [rel.get(r['job']['category'], 0) for r in rows]
    corpus_gains = [rel.get(j['category'], 0) for j in jobs]
    top = [r['hybrid_score'] for r in rows[:50]]
    pct = [r.get('match_percentage') for r in rows[:50]]
    return {
        'ndcg_at_10': round(ndcg(gains, corpus_gains), 4),
        'ndcg_at_25': round(ndcg(gains, corpus_gains, 25), 4),
        'precision_at_10_any': sum(g > 0 for g in gains[:10]) / 10,
        'precision_at_10_target': sum(g == 2 for g in gains[:10]) / 10,
        'top_score': round(top[0], 2) if top else None,
        'top10_range': round(top[0] - top[9], 2) if len(top) >= 10 else None,
        'top50_stdev': round(pstdev(top), 2) if top else None,
        'top20_distinct_scores': len({round(s, 1) for s in top[:20]}),
        'top50_tied_neighbours': sum(abs(a - b) < .05 for a, b in zip(top, top[1:])),
        'top50_distinct_displayed_percentages': len(set(pct)),
        'mean_score_target': round(mean([r['hybrid_score'] for r, g in zip(rows, gains) if g == 2] or [0]), 2),
        'mean_score_other': round(mean([r['hybrid_score'] for r, g in zip(rows, gains) if g == 0] or [0]), 2),
        'top10_categories': [r['job']['category'] for r in rows[:10]],
        'seconds': round(time.perf_counter() - started, 2),
    }


def evaluate():
    settings = Settings(_env_file=None, app_env='test')
    snapshot = SeededJobProvider().snapshot()
    jobs = [j.model_dump(mode='json') for j in snapshot.jobs]
    cases = []
    for persona in PERSONAS:
        for with_roles in (False, True):
            cases.append({'persona': persona['id'], 'preferences': with_roles, **run_case(persona, with_roles, settings, jobs, str(snapshot.reference_date))})
    keys = ('ndcg_at_10', 'ndcg_at_25', 'precision_at_10_any', 'precision_at_10_target', 'top10_range', 'top50_stdev', 'top20_distinct_scores', 'top50_tied_neighbours', 'top50_distinct_displayed_percentages', 'mean_score_target', 'mean_score_other')
    aggregate = {}
    for label, flag in (('without_preferences', False), ('with_preferences', True)):
        subset = [c for c in cases if c['preferences'] is flag]
        aggregate[label] = {k: round(mean(c[k] for c in subset if c[k] is not None), 4) for k in keys}
    return {'dataset': snapshot.version, 'records': len(jobs), 'weights': settings.matching_weights, 'aggregate': aggregate, 'cases': cases,
            'policy': 'Authored graded category relevance (2 target, 1 adjacent); graded nDCG with exponential gain; production CareerMatchingFlow without AI review.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path); args = parser.parse_args()
    report = evaluate(); body = json.dumps(report, indent=2)
    if args.output: args.output.write_text(body + '\n')
    print(json.dumps(report['aggregate'], indent=2))
    for c in report['cases']: print(c['persona'], c['preferences'], c['ndcg_at_10'], c['precision_at_10_target'], c['top_score'], c['top10_range'], c['top10_categories'][:5])
