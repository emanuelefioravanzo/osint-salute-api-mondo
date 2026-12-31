import os
import json
import time
import base64
import urllib.parse
import requests
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from google import genai

client = genai.Client()

DB_FILE = "api_db.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OSINTBeeHealthMonitor/1.0"
}

def decode_url(b64_str):
    return base64.b64decode(b64_str).decode("utf-8")

def load_db():
    if os.path.exists(DB_FILE):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"processed_ids": [], "outbreaks": []}

def save_db(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def fetch_global_bee_news():
    queries = [
        '("Aethina tumida" OR "small hive beetle") outbreak when:7d',
        '("American foulbrood" OR "Paenibacillus larvae") outbreak when:7d',
        '"Tropilaelaps" bees when:7d',
        '("Varroa destructor" OR "European foulbrood") bees when:7d',
        '("focolaio" api OR "peste americana" OR "Aethina tumida") when:7d'
    ]
    rss_base = decode_url("aHR0cHM6Ly9uZXdzLmdvb2dsZS5jb20vcnNzL3NlYXJjaD9xPQ==")
    items = []
    
    for q in queries:
        encoded_q = urllib.parse.quote(q)
        url = f"{rss_base}{encoded_q}&hl=en-US&gl=US&ceid=US:en"
        try:
            res = requests.get(url, headers=HEADERS, timeout=15)
            res.raise_for_status()
            root = ET.fromstring(res.content)
            for item in root.findall(".//item")[:8]:
                guid = item.findtext("guid") or item.findtext("link") or ""
                title = item.findtext("title") or ""
                link = item.findtext("link") or ""
                pub_date = item.findtext("pubDate") or ""
                source_el = item.find("source")
                source_name = source_el.text if source_el is not None else "Bollettino Veterinario/News"
                
                items.append({
                    "source_id": f"bee_{hash(guid)}",
                    "source": source_name,
                    "title": title,
                    "url": link,
                    "date": pub_date
                })
        except Exception as e:
            print(f"Errore query {q}:", e)
        
        time.sleep(3)
            
    print(f"Segnalazioni grezze raccolte dal mondo: {len(items)}")
    return items

def main():
    db = load_db()
    processed = set(db.get("processed_ids", []))
    raw_items = fetch_global_bee_news()
    
    new_items = [i for i in raw_items if i["source_id"] not in processed]
    
    if not new_items:
        print("Nessuna nuova segnalazione sulle malattie delle api.")
        return

    active_summary = [
        {"outbreak_id": o["outbreak_id"], "title": o["title"], "country": o["country"], "disease": o["disease"]}
        for o in db.get("outbreaks", [])[:50]
    ]

    prompt = f"""
    Sei un veterinario epidemiologo specializzato in patologia apistica (malattie delle api).
    Analizza queste NUOVE SEGNALAZIONI globali e confrontale con i FOCOLAI GIÀ ATTIVI.
    
    FOCOLAI GIÀ ATTIVI:
    {json.dumps(active_summary, ensure_ascii=False)}
    
    NUOVE SEGNALAZIONI:
    {json.dumps(new_items, ensure_ascii=False)}
    
    REGOLE RIGIDE DI FILTRAGGIO (TOLLERANZA ZERO):
    1. ACCETTA SOLO segnalazioni reali riguardanti: focolai di malattie delle api (Peste americana, Peste europea, Varroasi, Aethina tumida, Tropilaelaps, Nosemiasi, Acariosi, Virus delle ali deformi), quarantene sanitarie per apiari, morie anomale di colonie da patogeni o parassiti.
    2. SCARTA ("action": "ignore") TUTTO IL RESTO: articoli generici sul miele, ricette, pubblicità, studi accademici teorici senza un focolaio geografico, notizie generiche sull'ambiente o pesticidi non legati a malattie/parassiti specifici.
    3. AGGIORNAMENTO ("update"): Se riguarda un focolaio già presente in FOCOLAI GIÀ ATTIVI (stesso paese/regione e stessa malattia), NON creare un nuovo punto sulla mappa: impostala come "update" indicando l'"outbreak_id" esistente e scrivi un breve aggiornamento in italiano (max 2 frasi).
    4. NUOVO FOCOLAIO ("new"): Se è un nuovo focolaio reale, impostala come "new", genera un "outbreak_id" univoco (es. "bee_101"), scrivi il titolo in italiano, classifica la "disease" scegliendo ESCLUSIVAMENTE tra:
       - "Aethina tumida"
       - "Peste Americana"
       - "Peste Europea"
       - "Varroa"
       - "Tropilaelaps"
       - "Altra Patologia / Moria"
       Indica il paese ("country"), le coordinate geografiche precise ("lat", "lon") dell'area o regione colpita, la gravità da 1 a 5, e un riassunto fattuale in italiano (max 3 frasi) con eventuali misure di quarantena adottate.
    
    Restituisci SOLO un array JSON valido con questa struttura esatta, senza markdown o altro testo:
    [
      {{
        "action": "new" | "update" | "ignore",
        "outbreak_id": "id_esistente_o_nuovo",
        "disease": "Nome malattia dalla lista",
        "title": "Titolo in italiano",
        "country": "Paese",
        "lat": 12.34,
        "lon": 56.78,
        "severity": 4,
        "summary": "Riassunto in italiano",
        "source": "Nome fonte",
        "url": "link_originale"
      }}
    ]
    """

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )
        clean_json = response.text.strip().removeprefix("```json").removesuffix("```").strip()
        results = json.loads(clean_json)
        
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        kept = 0
        
        for res in results:
            if res["action"] == "update":
                for ob in db["outbreaks"]:
                    if ob["outbreak_id"] == res["outbreak_id"]:
                        ob["updates"].insert(0, {
                            "time": now_str,
                            "text": res["summary"],
                            "source": res["source"],
                            "url": res["url"]
                        })
                        ob["last_updated"] = now_str
                        kept += 1
                        break
            elif res["action"] == "new":
                db["outbreaks"].insert(0, {
                    "outbreak_id": res["outbreak_id"],
                    "disease": res["disease"],
                    "title": res["title"],
                    "country": res["country"],
                    "lat": res["lat"],
                    "lon": res["lon"],
                    "severity": res["severity"],
                    "last_updated": now_str,
                    "updates": [{
                        "time": now_str,
                        "text": res["summary"],
                        "source": res["source"],
                        "url": res["url"]
                    }]
                })
                kept += 1

        for item in new_items:
            processed.add(item["source_id"])
        db["processed_ids"] = list(processed)[-2000:]
        db["outbreaks"] = db["outbreaks"][:150]
        
        save_db(db)
        print(f"Elaborate {len(new_items)} segnalazioni: {kept} focolai reali salvati, {len(new_items) - kept} scartati.")
        
    except Exception as e:
        print("Errore elaborazione Gemini:", e)

if __name__ == "__main__":
    main()
