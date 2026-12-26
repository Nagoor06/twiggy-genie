"""Read-only keyword matching for menu discovery. Never infer a checkout command."""
import re
from difflib import SequenceMatcher

from .catalog import RESTAURANTS
from .language import NAMES, NUMBERS

FOODS = sorted({term for name in NAMES for term in name.split() if len(term) >= 3}
               - {"veg", "dum"})
# Common alternate spellings and recognizer output, scoped to menu search.
SOUNDS = {"idly": "idli", "sambhar": "sambar", "dhosa": "dosa", "dosai": "dosa",
          "dose": "dosa", "dosae": "dosa", "dossa": "dosa", "dosha": "dosa",
          "biriyani": "biryani", "briyani": "biryani", "panir": "paneer",
          "panner": "paneer", "wada": "vada", "vadai": "vada",
          "chili": "chilli", "masla": "masala", "chilly": "chilli", "chat": "chaat",
          "parantha": "paratha", "noodle": "noodles", "biryanee": "biryani"}
SHOP_SOUNDS = {"chat": "chaat", "chart": "chaat", "chatt": "chaat", "have": "hub",
               "up": "hub", "hubb": "hub", "caffay": "cafe", "junctions": "junction"}
IGNORE = set("""a an can could you i need just please want order would like some for in to do
    show give choose add select with dish dishes food menu menus more buy another
    option options cheapest fast fastest that one try from first last make it your
    give what are is the have any this these which how many now cart card hello ok
    okay yeah bro hey hi buddy meal snack place take get nice sweet light lunch dinner breakfast
    restaurants restaurant list help open find other available something anything
    under below above minutes budget limit price change remove set confirm cancel
    vegan vegetarian nonveg jain eggetarian prefer name good not no thanks""".split())


def tokens(text):
    return re.findall(r"[a-z]+|[0-9]+", text)


def similar(word, candidate):
    if word == candidate:
        return 1.0
    if len(word) >= 3 and candidate.startswith(word):
        return .88
    if min(len(word), len(candidate)) < 4 or abs(len(word)-len(candidate)) > 2:
        return 0
    ratio = SequenceMatcher(None, word, candidate).ratio()
    return ratio if ratio >= .78 else 0


def dish_terms(text):
    """Return AND terms for catalogue search. Weak matches only produce suggestions."""
    found, estimated = [], False
    for word in tokens(text):
        if len(word)<3 or word in IGNORE or word.isdigit():
            continue
        if word in FOODS:
            term = word
        elif word in SOUNDS:
            term = SOUNDS[word]
        else:
            matches = [(similar(word, candidate), candidate) for candidate in FOODS]
            score, term = max(matches)
            if score == 0 or sum(v == score for v, _ in matches)>1:
                continue
        if term not in found:
            found.append(term)
        estimated |= term != word
    return found, estimated


def restaurant_names(text, city, shown):
    """A branch number is an exact discriminator. A bare number is handled as an ordinal."""
    words = tokens(text)
    if not words or len(words)>14 or any(w in words for w in ("under","below","minutes","rupees")):
        return []
    number = None
    if words[-1] in NUMBERS or words[-1].isdigit():
        number = str(NUMBERS.get(words[-1], words[-1]))
        words.pop()
    words = [SHOP_SOUNDS.get(w,w) for w in words if w not in {
        "open","please","for","the","show","me","menu","at","of","from","go",
        "restaurant","choose","select","take","to","let","s","yeah","with","number","bro"}]
    if not words or len(words)>3:
        return []
    scope = [r for r in RESTAURANTS.values() if r.is_open and r.city==city
             and (not shown or r.id in shown)]
    hits = []
    for r in scope:
        *pieces, branch = tokens(r.name.lower())
        if number and number!=branch:
            continue
        if len(words)==1 and not number and (not shown or words[0] in FOODS):
            continue
        if len(words)>len(pieces):
            continue
        scores = [max(similar(w,t) for t in pieces) for w in words]
        if min(scores) and (max(scores)>=.88 or number):
            hits.append((sum(scores),r.id))
    return [rid for score,rid in hits if score==max(v for v,_ in hits)]


def ordinal(text):
    names = "first second third fourth fifth".split()
    m = re.fullmatch(r"(?:(?:okay|yeah|show|open|take|the|i'll|i’ll|go|with|add|choose|select|number|option|restaurant|dish) )*"
                     r"(first|second|third|fourth|fifth|one|two|three|four|five|[1-9]|1[0-9]|20)"
                     r"(?: one| option| restaurant| dish| menu| please)*", text)
    if not m:
        return None
    word=m[1]
    return names.index(word) if word in names else int(NUMBERS.get(word,word))-1


def edit_quantity(text, awaiting=False):
    """Handle homophones only inside a quantity instruction or a quantity follow-up."""
    m=re.fullmatch(r"(?:(?:please )?(?:make (?:it|that)|change (?:it )?to|quantity)(?: to)? )?"
                   r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|to|too|for)"
                   r"(?: portions?| plates?| servings?)?(?: please)?",text)
    if not m or not (awaiting or re.match(r"(?:please )?(?:make |change |quantity )",text)):
        return None, False
    word=m[1]
    sounds={"to":2,"too":2,"for":4}
    return int(sounds.get(word, NUMBERS.get(word,word))), word in sounds
