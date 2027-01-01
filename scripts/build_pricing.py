#!/usr/bin/env python3
"""
The Thrifting Den — pricing_data.json rebuild (monthly refresh)
Rebuilds ONLY the 5 price tables: size_ref, bs_ref, ss_ref, bss_ref, tog_ref.
Everything else carries over from the live base file, except a targeted
brand_rates fix for Seed Heritage pkeys.

Usage:
  python3 build_pricing.py <base_live.json> <report1.csv> <report2.csv> <out.json> [product_types.tsv]
    report1 = main price history (1 Jan 2025 -> end of refresh month)
    report2 = Try This evidence (trailing 12 months)

Locked recipe (Sep 2026 build, verified):
 - p = unit-expanded MEDIAN of per-unit GST-incl price (net+tax)/units
   (even count -> average of the two middle values)
 - pool = full-price only (discount == 0), non-BNWT/BNWOT
 - deep-discount outlier drop: rows with discount/gross >= 0.30 removed first
 - condition stripped (EUC-baseline); tool applies multiplier at lookup
 - brand from vendor, canonicalised (&/+/apostrophe/space); placeholder
   vendors fall back to a real brand named in the title; only a genuine
   override (vendor absent, a different multi-word brand present) is flagged
 - bundle exclusion via multi-item signals, NOT bare 'bundle'
   (Little Bundle brand + Babu bundler gown exempt)
 - strip resolved brand from title before style classification
 - License sub-style: Bonds Wondersuit + Bonds Sleepwear ONLY
 - Country Road -> split pool 'Country Road Heritage' (title has 'heritage')
   Seed Heritage -> split pool 'Seed core logo' (title has 'core logo') / 'Seed non-core'
 - tog_ref keyed Brand|Style|Substyle|Tog; named weights parsed
 - Try This (try/fr/tn): trailing 12mo, fr>=80% & tn>=5, flat p*1.075,
   full-price = discount_pct < 0.01; computed independently per table level
 - Nov 2026: any title containing 'shortalls' -> style 'Shortalls' (own pool),
   never Shorts. The tools fall back to Overalls data while a Shortalls pool is thin.
 - Nov 2026: "growsuit" counts as Zipsuit/Onesie (Snuggle Hunny, Wilson & Frenchy etc. list them as growsuits).
 - Nov 2026: dreamlands->Zipsuit; terry/lois suit + one piece->Romper; skort->Skirt; shacket->Jacket;
   henley/polo->LS/SS Top (sleeve from title, else polo default = whichever has more data);
   Boba wrap->Sleepwear; "transition suit"->Sleepwear with new substyle 'Transition Suit'.
 - Nov 2026: North South Merino added to MERINO_NAME_BRANDS (the brand name contains "merino", which is
   stripped with the brand before classification, so its titles never counted as merino). Merino-only brands'
   jumpers/pullovers/sweatshirts/hoodies now classify as 'Merino Sweatshirt/Jumper'.
 - Nov 2026: title rules stay primary; Shopify product type is only a fallback when the title
   gives 'Other' (optional 5th arg, a TSV of product_type<TAB>product_title). Made with ShopifyQL:
     FROM sales SHOW net_items_sold GROUP BY product_type, product_title
       SINCE 2025-01-01 UNTIL <end of refresh month> ORDER BY net_items_sold DESC LIMIT 20000
   stretch & grow -> Zipsuit/Onesie; summer suit/jumpsuit/boiler suit -> Playsuit.
 - Dec 2026 (Drea's decisions): sunsuit -> Romper. One 'Bodysuit' style (sub-styles Long Sleeve, Short Sleeve,
   Kimono, Singletsuit) and one 'Top' style (Short Sleeve, Long Sleeve, Singlet/Tank, Shirt/Blouse) replace
   LS/SS Bodysuit and LS/SS Top; titles with no sleeve stated price off the whole style pool.
   Dress sub-styles: Long Sleeve, Short Sleeve, Pinafore, Tulle. Swimwear (now checked before Set/Bundle/Romper):
   Swimsuit, Swim Set, Swim Separates (one piece of a swim outfit, e.g. a rash top with no bottoms).
   Nature Baby: Zipsuit/Onesie > Stretch & Grow, Dreamlands, Henley PJ Suit (henley PJ suits leave Sleepwear);
   Romper > Lottie, Tilly, Juno.
 - Dec 2026 FABRIC: Knitwear and Merino are no longer styles. Fabric comes from the title ('merino' or a
   merino-only brand = Merino, which beats 'knit'; 'knit'/'knitwear'/'pepi'/'crochet' = Knitwear) and table keys
   use '<Fabric> <Style>' (e.g. 'Merino Bodysuit|Long Sleeve', 'Knitwear Pants/Leggings|Pants'). Output gets
   "fabrics": ["Merino","Knitwear"]. Cardigans are Top > Cardigan; knit vests -> Jacket > Vest.
 - Dec 2026 (Drea): jumpers/pullovers/sweaters/sweatshirts/hoodies -> Sweats/Hoodies (sub-styles Sweatshirt, Hoodie,
   Jumper); trackies/trackpants/joggers/sweatpants -> Pants/Leggings > Trackpants.
 - Dec 2026 (Drea): more fabrics: Denim, Tulle, Linen, Rainwear (fabrics = Merino, Knitwear, Denim, Tulle, Linen,
   Rainwear; one per item, priority Merino > Rainwear > Denim > Tulle > Linen > Knitwear). Jacket > Denim/Rainwear,
   Pants > Denim and Dress > Tulle sub-styles are gone. Rain one-piece suits/overalls -> Rainwear Overalls, rain pants
   -> Rainwear Pants/Leggings, Therm all weather onesie/hoodie keep their style. '- tulle' after a dash is a colour.
   New Jacket sub-styles: Faux Fur/Sherpa, Windbreaker, Snowsuit/Pram Suit.
"""
import sys, re, json, collections, copy
import pandas as pd, numpy as np

BASE, R1_PATH, R2_PATH, OUT = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
PTYPE_PATH = sys.argv[5] if len(sys.argv)>5 else None   # optional: product_type<TAB>product_title (ShopifyQL)
LIVE = json.load(open(BASE))

# ---------- brand canonicalisation ----------
def norm_brand_key(s):
    return re.sub(r'\s+',' ', str(s).lower().replace('&','and').replace('+','and').replace("'",'')).strip()

CANON = {}
for b in LIVE.get('brands',[]):
    CANON[norm_brand_key(b)] = b
for k in LIVE['bs_ref']:
    b=k.split('|')[0]
    CANON.setdefault(norm_brand_key(b), b)
CANON_LOOSE = {}
for k,v in CANON.items():
    CANON_LOOSE.setdefault(k.replace(' ',''), v)

def canon_brand(b):
    if not b: return b
    k=norm_brand_key(b)
    return CANON.get(k) or CANON_LOOSE.get(k.replace(' ','')) or str(b).strip()

PLACEHOLDER = {'the thrifting den','gogenerosity','no brand','mixed brands',''}
MASTER = sorted(set(LIVE.get('brands',[])), key=lambda s:-len(s))
MASTER_NORM = [(m, norm_brand_key(m)) for m in MASTER]

def apply_pool_split(brand, title):
    t=str(title).lower()
    if brand=='Country Road':
        return 'Country Road Heritage' if 'heritage' in t else 'Country Road'
    if brand in ('Seed Heritage','Seed'):
        return 'Seed core logo' if 'core logo' in t else 'Seed non-core'
    return brand

def _title_norm(title):
    t=str(title).lower().replace('&',' and ').replace('+',' and ').replace("'",'')
    t=re.sub(r'[^a-z0-9 ]',' ',t); t=re.sub(r'\s+',' ',t).strip()
    return ' '+t+' '

def resolve_brand(vendor, title):
    v=str(vendor or '').strip(); vlow=v.lower()
    tnorm=_title_norm(title); vn=norm_brand_key(v)
    if vlow in PLACEHOLDER:
        for m,mn in MASTER_NORM:
            if (' '+mn+' ') in tnorm:
                return canon_brand(m), True
        return (v if v else 'Unknown'), True
    cv=canon_brand(v); cvn=norm_brand_key(cv)
    if (' '+vn+' ') in tnorm or (' '+cvn+' ') in tnorm or tnorm.strip().startswith(vn) or tnorm.strip().startswith(cvn):
        return cv, False
    vfirst=cvn.split(' ')[0]
    if len(vfirst)>=4 and (' '+vfirst+' ') in tnorm:
        return cv, False
    for m,mn in MASTER_NORM:
        if mn!=vn and mn!=cvn and ' ' in mn and (' '+mn+' ') in tnorm:
            return canon_brand(m), True
    return cv, False

# ---------- prefixes ----------
def split_vintage(title):
    m=re.match(r'^\s*vintage\s+(.*)',str(title),re.I)
    return (True, m.group(1)) if m else (False, str(title))

def strip_cond_prefix(title):
    t=str(title)
    m=re.match(r'^\s*(BNWT|BNWOT|BWNT)\b\s*',t,re.I)
    if m:
        return m.group(1).upper().replace('BWNT','BNWT'), t[m.end():]
    return None, t

# ---------- size ----------
def norm_size(text):
    dl=str(text).lower()
    m=re.search(r'(\d+)\s*-\s*(\d+)\s*m(?:onths?)?\b',dl)
    if m: return f"{m.group(1)}-{m.group(2)}m"
    if re.search(r'\bnewborn\b|\bnb\b',dl): return 'NB'
    if re.search(r'\bprem\b',dl): return 'Prem'
    m=re.search(r'(\d+)\s*-\s*(\d+)\s*y',dl)
    if m: return f"{m.group(1)}-{m.group(2)}y"
    m=re.search(r'(\d+)\s*y\b',dl)
    if m: return f"{m.group(1)}y"
    m=re.search(r'(\d+\.?\d*)\s*eu',dl)
    if m: return f"{m.group(1)}EU"
    m=re.search(r'(\d+)\s*m\b',dl)
    if m: return f"{m.group(1)}m"
    if re.search(r'\bsml?\b|\bsmall\b',dl): return 'sml'
    if re.search(r'\bmed\b|\bmedium\b',dl): return 'med'
    if re.search(r'\blrg\b|\blarge\b',dl): return 'lrg'
    return ''

# ---------- tog ----------
TOG_VALUES = LIVE.get('togs',[])
def parse_tog(text):
    d=str(text).lower()
    if 'duvet' in d: return 'duvet weight'
    if 'summer weight' in d or 'summer-weight' in d: return 'summer weight'
    if '3 season' in d or '3-season' in d or 'three season' in d: return '3 seasons'
    m=re.search(r'(\d+\.?\d*)\s*tog',d)
    if m:
        val=m.group(1)
        if '.' not in val: val=val+'.0'
        cand=val+' tog'
        return cand if cand in TOG_VALUES else None
    return None

# ---------- license ----------
LICENSE_WHITELIST=['disney','minnie mouse','mickey mouse','frozen','barbie','aladdin',
    'paw patrol','looney tunes','winnie the pooh','eeyore','tigger','little mermaid','elsa',
    'lion king','lilo','stitch','hot wheels','toy story','marvel','star wars','bluey']
LICENSE_EXCLUDE=['minnie bubs']
def is_license(title):
    t=str(title).lower()
    for ex in LICENSE_EXCLUDE:
        if ex in t: return False
    if re.search(r'\w\s+x\s+\w',t) and not re.search(r'\d\s*x\s*\d',t): return True
    if 'friends of bonds' in t: return True
    for w in LICENSE_WHITELIST:
        if w in t: return True
    return False

POLO_DEFAULT='SS'   # set at run time from titles that state a sleeve length (see __main__)
MERINO_NAME_BRANDS={norm_brand_key(x) for x in
    ['Merino Kids','Merino Country','Mokopuna Merino','Babu','Woolbabe',
     'Little Flock Of Horrors','Superfit','Dimples','North South Merino']}

FABRICS=('Merino','Knitwear','Denim','Tulle','Linen','Rainwear')   # Dec 2026: Denim/Tulle/Linen/Rainwear added (Drea)
NO_FABRIC_STYLES={'Matching Set','Bundle','Other','Wondersuit'}
RYK_BRANDS={norm_brand_key(x) for x in ['Rock Your Kid','Rock Your Baby']}
def is_rainwear(t, vendor_norm):
    # Dec 2026: rain gear (jackets, overalls, pants, one-piece suits, Therm all weather) is the Rainwear fabric
    if re.search(r'\brain\b|rainwear|raincoat|rain ?shell|\bsplash\b|storm ?jacket|stormlite|overpants|puddle|all weather|waterproof',t): return True
    if vendor_norm==norm_brand_key('Mud Mates'): return True
    if vendor_norm in {norm_brand_key('Crywolf'),norm_brand_key('Cry Wolf')} and re.search(r'play jacket|magic jacket',t): return True
    return False
def split_fabric(style):
    for f in FABRICS:
        if style.startswith(f+' '): return f, style[len(f)+1:]
    return '', style

def classify_style(title_no_brand, vendor_norm):
    t=str(title_no_brand).lower()
    is_ss=bool(re.search(r'\bss\b|short sleeve',t))
    is_ls=bool(re.search(r'\bls\b|long sleeve',t))
    is_mer=('merino' in t) or (vendor_norm in MERINO_NAME_BRANDS)
    def has(p): return bool(re.search(p,t))
    if has(r'wondersleep'): base='Sleepwear'
    elif vendor_norm=='boba' and has(r'wrap'): base='Sleepwear'   # worn mostly while baby sleeps
    elif has(r'wondersuit|\bws\b|cozysuit|stretchies|wonderwarm|wondercool|chesty ?suit|chestysuit|organics? suit|tech ?suit|newbies|rib wondersuit|soft threads suit|kimono suit|easysuit'): base='Wondersuit'
    # Dec 2026: henley PJ suits are one-piece suits -> Zipsuit/Onesie (sub-style 'Henley PJ Suit'); PJ sets stay Sleepwear
    elif has(r'henley') and has(r'(?:pj|pyjama) ?suit'): base='Zipsuit/Onesie'
    elif has(r'swaddle|sleep ?bag|sleeping bag|\bpj\b|pyjama|gown|nightie|sleepsuit|sleep suit|sleeping suit|sleepwear|cocoon|transition suit'): base='Sleepwear'
    elif has(r'zipsuit|\bonesie\b|grow ?suit|stretch\s*(?:&|and|n|\+)?\s*grow|dreamlands?'): base='Zipsuit/Onesie'   # Dec 2026: '&' was missed
    # Dec 2026: swimwear before Bundle/Set/Romper so 'swim set', '2 piece swimsuit', 'one piece swimsuit' stay Swimwear
    elif has(r'swim|togs|rashie|rash ?(?:top|vest|suit|guard)|bikini|bathers|tankini'): base='Swimwear'
    elif has(r'\b\d+\s*(?:piece|pack)\b|\bx\d+\b|mystery|mixed brand'): base='Bundle'
    elif has(r'\bset\b|piece set|matching set'): base='Matching Set'
    # Dec 2026: 'dress + bloomers' / 'top & bloomers' (no word 'set') are 2-piece sets, not Bloomers (Quincy Mae etc.)
    elif has(r'(?:dress|top|tee|blouse|shirt|tunic|peplum|singlet|tank|cami)\s*(?:&|\+|and|with)\s*(?:matching\s+)?bloomers?'): base='Matching Set'
    elif has(r'sunsuit|sun suit'): base='Romper'   # Dec 2026 (Drea): sunsuits are a 'fancier bodysuit' -> Romper
    elif has(r'playsuit|summer suit|jumpsuit|boiler ?suit'): base='Playsuit'
    # Dec 2026: Nature Baby lottie suit / tilly suit / juno romper -> Romper (lottie + tilly titles used to fall to 'Other')
    elif has(r'romper|camper ?suit|shortie|bubblesuit|balletsuit|one ?piece|terry suit|lois suit|lottie|tilly suit|\bjuno\b'): base='Romper'
    # Dec 2026: one 'Bodysuit' style; sleeve / kimono / singletsuit are sub-styles (see classify_substyle)
    elif has(r'bodysuit|singletsuit'):
        base='Bodysuit'
    elif has(r'shortalls?'): base='Shortalls'   # must sit before Overalls and Shorts
    elif has(r'overall|dungaree'): base='Overalls'
    elif has(r'bloomer'): base='Bloomers'
    # Dec 2026: cardigans and jumpers are Top sub-styles (fabric Knitwear/Merino is separate, see classify_style)
    # Dec 2026 (Drea): trackies -> Pants/Leggings > Trackpants; jumpers/pullovers/sweatshirts/hoodies -> Sweats/Hoodies
    elif has(r'trackie|track ?pant|jogger|sweat ?pant'): base='Pants/Leggings'
    elif has(r'cardigan|\bcardi\b|bolero') and not has(r'sweatshirt|hoodie'): base='Top'
    elif has(r'sweatshirt|hoodie|sweat|jumper|pullover'): base='Sweats/Hoodies'
    elif has(r'jacket|shacket|blazer|bomber|puffer|coat|vest|rainwear|rain all in one|pram ?suit|snow ?suit|padded suit|windbreaker|wind breaker'): base='Jacket'
    elif has(r'dress'): base='Dress'
    elif has(r'skirt|skort'): base='Skirt'
    elif has(r'swim|togs|rashie|bikini|swimsuit'): base='Swimwear'
    elif has(r'socks|tights|mittens|beanie|\bhat\b|bib|headband|accessor'): base='Accessories'
    elif has(r'legging|pants|jeans|chino|harem|trouser'): base='Pants/Leggings'
    elif has(r'henley'): base='Top'
    elif has(r'\btee\b|t-shirt|tshirt|singlet|tank|\btop\b|shirt|blouse'):
        base='Top'
    elif has(r'shorts?|boardies'): base='Shorts'
    elif has(r'boots|sandal|shoes|sneakers|slipper|footwear|jandal|crocs'): base='Footwear'
    elif has(r'\bpolo\b') and not has(r'coverall'):
        base='Top'
    elif is_mer:
        if 'legging' in t or 'pant' in t: base='Pants/Leggings'
        elif 'bodysuit' in t: base='Bodysuit'
        else: base='Top'
    else: base='Other'
    if base=='Other' and has(r'\bknit|knitwear'): base='Top'   # bare 'knit' items used to be Knitwear (mostly jumpers/cardis)
    if base in ('SS Top','LS Top'): base='Top'   # Dec 2026: one 'Top' style, sleeve etc. as sub-styles
    # Dec 2026: fabric is its own dimension. Merino always wins over knit ('merino knit' = Merino).
    # The pricing tables key the style as '<Fabric> <Style>' (e.g. 'Merino Bodysuit', 'Knitwear Pants/Leggings');
    # the tools show Style + Fabric separately and put them back together for lookups.
    # Dec 2026 (Drea): Denim, Tulle, Linen and Rainwear are fabrics too. One fabric per item, in this order:
    # Merino > Rainwear > Denim > Tulle > Linen > Knitwear.
    is_rain=is_rainwear(t, vendor_norm)
    if is_rain:
        # rain gear keeps its own style: one-piece suits price like rain overalls (~$30), pants stay pants
        if base in ('Zipsuit/Onesie','Sweats/Hoodies','Footwear','Accessories'): pass   # e.g. Therm all weather onesie/hoodie
        elif has(r'overall|coverall|rain ?suit|splash ?suit|all in one|jumpsuit|puddle ?suit'): base='Overalls'
        elif has(r'pants|overpant|trouser'): base='Pants/Leggings'
        else: base='Jacket'
    t_nocol=re.sub(r' - [^(]*','',t)   # Jamie Kay etc. use colour names like '- tulle' after a dash
    if is_mer: fabric='Merino'
    elif is_rain and base not in ('Footwear','Accessories'): fabric='Rainwear'
    elif has(r'denim|\bjeans?\b'): fabric='Denim'
    elif re.search(r'tulle|tutu',t_nocol) or (has(r'circus') and vendor_norm in RYK_BRANDS and base=='Dress'): fabric='Tulle'
    elif has(r'\blinen'): fabric='Linen'
    elif has(r'\bknit|knitwear|\bpepi\b|crochet'): fabric='Knitwear'
    else: fabric=''
    if fabric and base not in NO_FABRIC_STYLES: base=fabric+' '+base
    return base

def classify_substyle(style, title, brand):
    style=split_fabric(style)[1]   # Dec 2026: sub-styles don't depend on fabric
    t=str(title).lower()
    def has(p): return bool(re.search(p,t))
    if brand=='Bonds' and style in ('Wondersuit','Sleepwear') and is_license(title):
        return 'License'
    if style=='Wondersuit':
        if has(r'cozysuit'): return 'Cozysuit'
        if has(r'wondercool'): return 'Wondercool'
        if has(r'wonderwarm'): return 'Wonderwarm'
        if has(r'stretchies'): return 'Stretchies'
        if has(r'rib wondersuit|ribbed wondersuit|\brib\b'): return 'Rib Wondersuit'
        if has(r'chesty ?suit|chestysuit'): return 'Chesty Suit'
        if has(r'organics? suit'): return 'Organics Suit'
        if has(r'tech ?suit'): return 'Tech Suit'
        if has(r'newbies'): return 'Newbies'
        if has(r'wondersuit'): return 'Wondersuit'
        return ''
    if style=='Sleepwear':
        if has(r'transition suit'): return 'Transition Suit'   # Love To Dream etc.
        if has(r'swaddle'): return 'Swaddle'
        if has(r'sleep ?bag|sleeping bag'): return 'Sleep Bag'
        if has(r'sleep ?suit|sleeping suit'): return 'Sleep Suit'
        if has(r'pj suit|pyjama suit'): return 'PJ Suit'
        if has(r'\bpj\b|pj set|pyjama'): return 'PJ Set'
        if has(r'gown|nightie'): return 'Gown'
        if has(r'cocoon'): return 'Cocoon'
        return ''
    if style=='Jacket':
        # Dec 2026: Denim and Rainwear are fabrics now (not Jacket sub-styles)
        if has(r'snow ?suit|pram ?suit|padded suit'): return 'Snowsuit/Pram Suit'
        if has(r'fleece(?! lined)'): return 'Fleece'
        if has(r'puffer|puffa'): return 'Puffer'
        if has(r'vest'): return 'Vest'
        if has(r'wind ?breaker'): return 'Windbreaker'
        if has(r'(?:faux fur|\bfur\b|furry|teddy|sherpa|fluffy|boucle)(?! ?lined| trim)'): return 'Faux Fur/Sherpa'
        if has(r'knit'): return 'Knit Jacket'
        return ''
    if style=='Pants/Leggings':
        if has(r'trackie|track ?pant|jogger|sweat ?pant'): return 'Trackpants'
        if has(r'legging|jegging'): return 'Leggings'
        if has(r'pants|trouser|chino|harem|\bjeans?\b'): return 'Pants'   # Dec 2026: Denim is a fabric now
        return ''
    if style=='Sweats/Hoodies':
        if has(r'hoodie|hood\b'): return 'Hoodie'
        if has(r'jumper|pullover|sweater|jersey'): return 'Jumper'
        if has(r'sweat'): return 'Sweatshirt'
        return ''
    if style=='Footwear':
        if has(r'booties|soft sole'): return 'Booties/Soft sole'
        if has(r'gumboot'): return 'Gumboots'
        if has(r'boots'): return 'Boots'
        if has(r'sandal|slide|jandal'): return 'Sandals/Slides'
        if has(r'slipper'): return 'Slippers'
        if has(r'flats|ballet'): return 'Flats'
        if has(r'sneaker|trainer|shoe'): return 'Sneakers'
        return ''
    if style=='Bodysuit':   # Dec 2026
        if has(r'kimono'): return 'Kimono'
        if has(r'singletsuit'): return 'Singletsuit'
        if has(r'long sleeve|\bls\b'): return 'Long Sleeve'
        if has(r'short sleeve|\bss\b'): return 'Short Sleeve'
        return ''
    if style=='Romper':     # Dec 2026: Nature Baby named styles
        if has(r'lottie'): return 'Lottie'
        if has(r'tilly'): return 'Tilly'
        if has(r'\bjuno\b'): return 'Juno'
        if has(r'georgie'): return 'Georgie'   # Drea 19 Dec
        if has(r'quincy'): return 'Quincy'     # Drea 22 Dec
        if has(r'camper ?suit'): return 'Camper Suit'   # Drea 22 Dec: camper suits are rompers now
        return ''
    if style=='Zipsuit/Onesie':
        # Dec 2026: Nature Baby named styles first
        if has(r'stretch\s*(?:&|and|n|\+)?\s*grow'): return 'Stretch & Grow'
        if has(r'dreamland'): return 'Dreamlands'
        if has(r'henley'): return 'Henley PJ Suit'
        if has(r'zipsuit'): return 'Zipsuit'
        if has(r'onesie'): return 'Onesie'
        return ''
    if style=='Top':        # Dec 2026 (titles with no sleeve stated price off the whole Top pool)
        if has(r'cardigan|\bcardi\b|bolero'): return 'Cardigan'
        if has(r'singlet|\btank'): return 'Singlet/Tank'
        if has(r'blouse|(?<![a-z])(?<!t-)(?<!t )(?<!polo )shirt'): return 'Shirt/Blouse'
        if has(r'long sleeve|\bls\b'): return 'Long Sleeve'
        if has(r'short sleeve|\bss\b'): return 'Short Sleeve'
        if has(r'henley'): return 'Long Sleeve'
        return ''
    if style=='Dress':      # Dec 2026
        if has(r'pinafore'): return 'Pinafore'
        # Dec 2026: Tulle is a fabric now (incl. Rock Your Kid/Baby circus dresses), see classify_style
        if has(r'long sleeve|\bls\b'): return 'Long Sleeve'
        if has(r'short sleeve|\bss\b'): return 'Short Sleeve'
        return ''
    if style=='Swimwear':   # Dec 2026: a 'separate' is one piece of a swim outfit, e.g. a rash top with no bottoms
        if has(r'\bset\b|bikini|tankini|two ?piece|2 ?piece|2pc'): return 'Swim Set'
        if has(r'rash ?suit'): return 'Swimsuit'
        if has(r'rash|swim ?(?:top|shirt|tee|short|trunk|legging|pant|nappy|skirt)|boardshort|boardies|trunks|nappy'): return 'Swim Separates'
        if has(r'swimsuit|one ?piece|bathers|togs|swim ?suit|swim ?romper|swimmers'): return 'Swimsuit'
        return ''
    if style=='Bundle':
        if has(r'mystery'): return 'Mystery Bundle'
        return 'Single-style Bundle'
    return ''

# ---------- product-type fallback ----------
# Title keywords stay primary (they are finer than Shopify's product types). Only when the
# title gives 'Other' do we fall back to the product type, and only for unambiguous ones.
PTYPE_STYLE = {'Dresses':'Dress','Footwear':'Footwear','Pants & Leggings':'Pants/Leggings',
    'Sleepwear':'Sleepwear','Short Sleeve Tops':'Top','Long Sleeve Top':'Top',
    'Shorts, Skirts & Bloomers':'Shorts','Sweats & Hoodies':'Sweats/Hoodies','Knitwear':'Knitwear Top',
    'Jackets & Rainwear':'Jacket','Swimwear':'Swimwear','Accessories':'Accessories',
    'Matching Sets':'Matching Set','Overalls & Playsuits':'Playsuit'}
PTYPE = {}
if PTYPE_PATH:
    for line in open(PTYPE_PATH, encoding='utf-8'):
        a=line.rstrip('\n').split('\t')
        if len(a)>=2 and a[0]: PTYPE[a[1].strip().lower()]=a[0]

# ---------- load reports ----------
def load_report(path):
    df=pd.read_csv(path)
    df.columns=['title','variant','vendor','gross','disc','net','tax','units']
    df=df.iloc[1:].copy()
    for c in ['gross','disc','net','tax','units']:
        df[c]=pd.to_numeric(df[c],errors='coerce')
    df=df[df.units>0].copy()
    df['dr']=(-df.disc/df.gross).replace([np.inf,-np.inf],0).fillna(0)
    df['pu']=(df.net+df.tax)/df.units
    return df

BUNDLE_SIG=re.compile(r'\b\d+\s*(?:piece|pack)\b|\bx\s*\d+\b|mystery|mixed brand|baby basics mystery',re.I)
SERVICE_SIG=re.compile(r'sell with us service|closet cashout|gogenerosity pay-it-forward|graphics card'
    r'|processing time|express processing|printer access|homepage feature|boost homepage'
    r'|\bprocessing\b|gift card|shipping',re.I)
JUNK_WORDS=re.compile(r'\bseconds\b|deadstock|dead stock|\bfree\b',re.I)

def is_bundle_exclude(title, brand):
    t=str(title)
    if brand=='Little Bundle': return False
    if re.search(r'babu.*bundl',t,re.I): return False
    return bool(BUNDLE_SIG.search(t))

def process(df, full_price_only):
    recs=[]; flags=[]
    for _,r in df.iterrows():
        title=str(r.title) if pd.notna(r.title) else ''
        if not title.strip(): continue
        if r.pu<=0: continue
        if r.dr>=0.30: continue
        if SERVICE_SIG.search(title): continue
        if JUNK_WORDS.search(title): continue
        vintage,t_noV=split_vintage(title)
        cond_prefix,t_noC=strip_cond_prefix(t_noV)
        brand,flagged=resolve_brand(r.vendor,t_noC)
        if is_bundle_exclude(title,brand): continue
        bnwt = cond_prefix in ('BNWT','BNWOT')
        if full_price_only and r.dr>1e-9: continue
        bn=norm_brand_key(brand)
        t_clean=re.sub(re.escape(bn),' ',re.sub(r'[^a-z0-9 ]',' ',t_noC.lower())) if bn else t_noC.lower()
        style=classify_style(t_clean, norm_brand_key(brand))
        if style=='Other' and PTYPE:
            style=PTYPE_STYLE.get(PTYPE.get(title.strip().lower(),''),'Other')
        substyle=classify_substyle(style,t_noC,brand)
        size=norm_size(t_noC); tog=parse_tog(t_noC)
        pool_base=apply_pool_split(brand,t_noC)
        pool=('Vintage '+pool_base) if vintage else pool_base
        recs.append(dict(brand=pool,base_brand=brand,style=style,substyle=substyle,
                         size=size,tog=tog,pu=float(r.pu),units=int(r.units),
                         bnwt=bnwt,flagged=flagged,title=title,_fp=(r.dr<0.01)))
        if flagged: flags.append((title,str(r.vendor),pool))
    return recs,flags

def wmedian(vals,weights):
    pairs=sorted(zip(vals,weights)); tot=sum(w for _,w in pairs)
    if tot<=0: return pairs[0][0]
    lo_pos=(tot-1)//2; hi_pos=tot//2
    c=0; lo_val=hi_val=None
    for v,w in pairs:
        nc=c+w
        if lo_val is None and nc>lo_pos: lo_val=v
        if hi_val is None and nc>hi_pos: hi_val=v; break
        c=nc
    return (lo_val+hi_val)/2

def build_price_tables(recs):
    pool=[r for r in recs if not r['bnwt'] and r['style']!='Other']
    def agg(keyfn):
        g=collections.defaultdict(lambda:([],[]))
        for r in pool:
            k=keyfn(r)
            if k is None: continue
            g[k][0].append(r['pu']); g[k][1].append(r['units'])
        return {k:{'p':round(wmedian(v,w),2),'n':int(sum(w))} for k,(v,w) in g.items()}
    size_ref=agg(lambda r: f"{r['brand']}|{r['style']}|{r['size']}" if r['size'] else None)
    bs_ref  =agg(lambda r: f"{r['brand']}|{r['style']}")
    ss_ref  =agg(lambda r: f"{r['brand']}|{r['style']}|{r['substyle']}|{r['size']}" if (r['substyle'] and r['size']) else None)
    bss_ref =agg(lambda r: f"{r['brand']}|{r['style']}|{r['substyle']}" if r['substyle'] else None)
    tog_ref =agg(lambda r: f"{r['brand']}|{r['style']}|{r['substyle']}|{r['tog']}" if (r['substyle'] and r['tog']) else None)
    return size_ref,bs_ref,ss_ref,bss_ref,tog_ref

def build_try(recs12, tables):
    size_ref,bs_ref,ss_ref,bss_ref,tog_ref=tables
    pool=[r for r in recs12 if not r['bnwt'] and r['style']!='Other']
    def stats(keyfn):
        g=collections.defaultdict(lambda:[0,0])
        for r in pool:
            k=keyfn(r)
            if k is None: continue
            g[k][1]+=r['units']
            if r['_fp']: g[k][0]+=r['units']
        return g
    def apply(tbl,keyfn):
        g=stats(keyfn)
        for k,ent in tbl.items():
            fu,tu=g.get(k,[0,0])
            if tu>=5 and fu/tu>=0.80:
                ent['try']=round(ent['p']*1.075,2); ent['fr']=round(100*fu/tu); ent['tn']=int(tu)
    apply(size_ref, lambda r: f"{r['brand']}|{r['style']}|{r['size']}" if r['size'] else None)
    apply(bs_ref,   lambda r: f"{r['brand']}|{r['style']}")
    apply(ss_ref,   lambda r: f"{r['brand']}|{r['style']}|{r['substyle']}|{r['size']}" if (r['substyle'] and r['size']) else None)
    apply(bss_ref,  lambda r: f"{r['brand']}|{r['style']}|{r['substyle']}" if r['substyle'] else None)
    apply(tog_ref,  lambda r: f"{r['brand']}|{r['style']}|{r['substyle']}|{r['tog']}" if (r['substyle'] and r['tog']) else None)

if __name__=='__main__':
    r1=load_report(R1_PATH); r2=load_report(R2_PATH)
    # Polo/Henley with no sleeve stated: default to whichever has more data (explicit titles only)
    _p=r1[r1.title.astype(str).str.contains(r'\bpolo\b',case=False,regex=True)]
    _ls=int(_p[_p.title.astype(str).str.contains(r'long sleeve|\bls\b',case=False,regex=True)].units.sum())
    _ss=int(_p[_p.title.astype(str).str.contains(r'short sleeve|\bss\b',case=False,regex=True)].units.sum())
    POLO_DEFAULT='LS' if _ls>_ss else 'SS'
    print('Polo default:',POLO_DEFAULT,'(explicit LS',_ls,'vs SS',_ss,')')
    print("R1 rows",len(r1),"R2 rows",len(r2))
    recs_fp,flags=process(r1,full_price_only=True)
    print("full-price records:",len(recs_fp))
    tables=build_price_tables(recs_fp)
    size_ref,bs_ref,ss_ref,bss_ref,tog_ref=tables
    print("size",len(size_ref),"bs",len(bs_ref),"ss",len(ss_ref),"bss",len(bss_ref),"tog",len(tog_ref))
    recs12,_=process(r2,full_price_only=False)
    build_try(recs12,tables)
    ntry=sum(1 for t in tables for v in t.values() if 'try' in v)
    print("Try This:",ntry)
    out=dict(LIVE)
    out['size_ref'],out['bs_ref'],out['ss_ref'],out['bss_ref'],out['tog_ref']=tables
    # make sure every substyle the build produces is offered in the tool's dropdown
    subs=copy.deepcopy(LIVE.get('substyles',{}))
    for k in list(bss_ref)+list(ss_ref):
        p=k.split('|')
        if len(p)>=3 and p[2]:
            lst=subs.setdefault(split_fabric(p[1])[1],[])   # Dec 2026: sub-style lists are per base style
            if p[2] not in lst: lst.append(p[2])
    for k in subs: subs[k]=sorted(subs[k])
    # Dec 2026: LS/SS Bodysuit merged into one 'Bodysuit' style with sub-styles in this order
    subs.pop('LS Bodysuit',None); subs.pop('SS Bodysuit',None)
    BODY_ORDER=['Long Sleeve','Short Sleeve','Kimono','Singletsuit']
    subs['Bodysuit']=BODY_ORDER+[s for s in subs.get('Bodysuit',[]) if s not in BODY_ORDER]
    # Dec 2026: SS/LS Top merged into 'Top'; Dress and Swimwear get sub-styles (fixed order)
    subs.pop('LS Top',None); subs.pop('SS Top',None)
    for k,order in (('Top',['Short Sleeve','Long Sleeve','Singlet/Tank','Shirt/Blouse']),
                    ('Dress',['Long Sleeve','Short Sleeve','Pinafore']),
                    ('Swimwear',['Swimsuit','Swim Set','Swim Separates'])):
        subs[k]=order+[s for s in subs.get(k,[]) if s not in order]
    out['substyles']=subs
    # Dec 2026: Knitwear and Merino are fabrics, not styles. Drop the old style names and their sub-style lists.
    OLD_STYLES={'LS Bodysuit','SS Bodysuit','LS Top','SS Top','Knitwear'}
    for k in list(subs):
        if k in OLD_STYLES or split_fabric(k)[0]: subs.pop(k)
    subs['Top']=['Short Sleeve','Long Sleeve','Singlet/Tank','Shirt/Blouse','Cardigan']+[x for x in subs.get('Top',[]) if x not in ('Short Sleeve','Long Sleeve','Singlet/Tank','Shirt/Blouse','Cardigan','Jumper','Kimono/Wrap','Singlet')]
    subs['Sweats/Hoodies']=['Sweatshirt','Hoodie','Jumper']+[x for x in subs.get('Sweats/Hoodies',[]) if x not in ('Sweatshirt','Hoodie','Jumper','Trackpants')]
    subs['Pants/Leggings']=['Pants','Leggings','Trackpants']+[x for x in subs.get('Pants/Leggings',[]) if x not in ('Pants','Leggings','Denim','Trackpants')]
    # Dec 2026: Denim/Rainwear/Tulle moved to fabrics; new Jacket sub-styles (Drea)
    JK=['Puffer','Vest','Fleece','Faux Fur/Sherpa','Windbreaker','Snowsuit/Pram Suit','Knit Jacket']
    subs['Jacket']=JK+[x for x in subs.get('Jacket',[]) if x not in JK+['Denim','Rainwear']]
    subs['Dress']=[x for x in subs.get('Dress',[]) if x!='Tulle']
    out['substyles']=subs
    out['fabrics']=list(FABRICS)   # the tools read this to know the tables use '<Fabric> <Style>' keys
    st=[s for s in LIVE.get('styles',[]) if s not in OLD_STYLES and not split_fabric(s)[0]]
    for s_ in ('Bodysuit','Top'):
        if s_ not in st: st.append(s_)
    out['styles']=sorted(st,key=str.lower)
    br=copy.deepcopy(LIVE['brand_rates'])
    sh=br.get('seed heritage')
    if sh and 'variants' in sh:
        for v in sh['variants']:
            lbl=v.get('label','').lower()
            if 'non' in lbl and 'core' in lbl: v['pkey']='Seed non-core'
            elif 'core' in lbl or 'logo' in lbl: v['pkey']='Seed core logo'
    out['brand_rates']=br
    if LIVE.get('new_booking_rates'): out['new_booking_rates']=copy.deepcopy(LIVE['new_booking_rates'])   # SWU rates for new bookings only
    json.dump(out,open(OUT,'w'),ensure_ascii=False,separators=(',',':'))
    import os
    json.dump(sorted(set(flags)),open(os.path.join(os.path.dirname(os.path.abspath(OUT)),'brand_flags.json'),'w'),ensure_ascii=False,indent=1)
    print("WROTE",OUT,"flags:",len(set(flags)))
