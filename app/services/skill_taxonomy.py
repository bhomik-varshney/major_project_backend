"""Central, conservative equivalence map. Related technologies never satisfy a requirement."""
import re
from functools import lru_cache
import unicodedata

ALIASES = {
    'js':'javascript','ts':'typescript','py':'python','ml':'machine learning',
    'nlp':'natural language processing','postgres':'postgresql','k8s':'kubernetes',
    'react.js':'react','reactjs':'react','node':'node.js','nodejs':'node.js',
    'rest api':'rest apis','restful api':'rest apis','restful apis':'rest apis','rest':'rest apis',
    'amazon web services':'aws','microsoft azure':'azure','gcp':'google cloud',
    'quality assurance':'software testing','qa':'software testing','testing':'software testing',
    'ci / cd':'ci/cd','powerbi':'power bi','sklearn':'scikit-learn','scikit learn':'scikit-learn',
    'natural-language processing':'natural language processing','llm':'llms',
    'rag':'retrieval augmented generation','react-native':'react native',
}
RELATED = {frozenset(pair) for pair in [('python','java'),('aws','azure'),('aws','google cloud'),('react','vue'),('mysql','postgresql')]}
# Skill equivalence can expand without rewriting existing lexical indexes or the
# frozen fixture's searchable text. These aliases are applied to skill fields.
CANONICAL_ONLY_ALIASES = {'ai':'artificial intelligence',
    'hugging face transformers':'transformers','huggingface transformers':'transformers','microsoft excel':'excel','ms excel':'excel',
    'tailwind':'tailwind css','golang':'go','node js':'node.js','model context protocol':'mcp','drf':'django rest framework'}
# Version suffixes ("React 19", "Python3", "HTML5") name the same skill. Only these
# bases are stripped so that versioned names such as "ROS 2" stay distinct.
VERSIONED = {'python','react','angular','vue','html','css','java','node.js','next.js','postgresql','mysql','django','typescript','javascript',
    'bootstrap','tailwind css','php','swift','kotlin','spring boot','c#','ruby','rails','laravel','flutter','dart','tensorflow','opencv','unity','android','ios'}
VERSION_PATTERN = re.compile(r'^(.*?)[\s-]*v?\d+(?:\.\d+)*\+?$')
# One explicitly listed skill is evidence of a broader listed skill (LangGraph -> LLMs).
# Matching credits these partially and labels them "inferred", never as exact.
IMPLIES = {}
for _sources,_targets in [
    (('langchain','langgraph','llamaindex','llama index','crewai','openai agents sdk','openai api','groq llm api','groq','ollama','transformers','peft','qlora','lora','vllm','autogen'),('llms',)),
    (('pytorch','tensorflow','keras','jax'),('deep learning','machine learning')),
    (('scikit-learn','xgboost','lightgbm'),('machine learning',)),
    (('spacy','nltk','transformers'),('natural language processing',)),
    (('opencv','mediapipe','yolo'),('computer vision',)),
    (('fastapi','flask','django rest framework','express','spring boot'),('rest apis',)),
    (('github actions','gitlab ci','jenkins','circleci'),('ci/cd',)),
    (('typescript',),('javascript',)),
    (('next.js','react three fiber'),('react',)),
    (('pytest','jest','junit','vitest','mocha'),('unit testing',)),
    (('power bi','tableau','matplotlib','seaborn','plotly','looker'),('data visualization',)),
    (('postgresql','mysql','sqlite','oracle','sql server'),('sql',)),
    (('docker compose',),('docker',)),
]:
    for _source in _sources:IMPLIES.setdefault(_source,[]).extend(t for t in _targets if t not in IMPLIES.get(_source,[]))
TRANSFER = {
    ('python','django'):'Python is a foundation for learning Django.',
    ('javascript','typescript'):'JavaScript experience can help when learning TypeScript.',
    ('sql','postgresql'):'SQL knowledge can transfer to PostgreSQL, but it does not establish PostgreSQL proficiency.',
    ('react','react native'):'React concepts may transfer to React Native; mobile development still needs validation.',
    ('software testing','test automation'):'Testing concepts may help with automation, but automation experience is not confirmed.',
}

def _alias(text):
    return CANONICAL_ONLY_ALIASES.get(text,ALIASES.get(text,text))

def canonical_skill(value):
    text=' '.join(unicodedata.normalize('NFKC',str(value)).casefold().split())
    # "Groq (Llama 3.3 70B)" / "JavaScript (ES6+)": the qualifier does not change the skill.
    bare=re.sub(r'\s*\([^()]*\)$','',text).strip()
    if bare:text=bare
    match=VERSION_PATTERN.match(text)
    if match and _alias(match[1].strip()) in VERSIONED:text=match[1].strip()
    return _alias(text)

def implied_skills(normalized):
    return [t for t in IMPLIES.get(normalized,[]) if t!=normalized]

def relationship(left,right):
    a,b=canonical_skill(left),canonical_skill(right)
    if a==b:return 'exact' if str(left).strip().casefold()==str(right).strip().casefold() else 'synonym'
    if (a,b) in TRANSFER:return 'transferable'
    if frozenset((a,b)) in RELATED:return 'related'
    return 'unrelated'

def normalize_label(value):
    text=' '.join(unicodedata.normalize('NFKC',str(value)).casefold().replace('_',' ').split())
    for a,b in [('bangalore','bengaluru'),('gurgaon','gurugram'),('back-end','backend'),('front-end','frontend'),('full-stack','fullstack'),('full stack','fullstack'),('ui/ux','ui ux')]:text=text.replace(a,b)
    return text

# Phrase aliases applied before lexical tokenization; boundaries protect Java/JS etc.
PHRASES=tuple(sorted(ALIASES.items(),key=lambda pair:-len(pair[0])))
PHRASE_PATTERN=re.compile(r'(?<![\w])('+'|'.join(re.escape(a) for a,_ in PHRASES)+r')(?![\w])')

@lru_cache(maxsize=32768)
def normalize_phrases(text):
    text=normalize_label(text)
    # One substitution pass avoids cascading aliases and retains punctuation languages.
    return PHRASE_PATTERN.sub(lambda m:ALIASES[m[0]],text)
