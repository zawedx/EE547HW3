import http.server
import urllib.parse
import json
import re
import sys
import os
import datetime
import traceback

papers_data = []
corpus_analysis_data = {}

def load_data():
    global papers_data, corpus_analysis_data
    
    papers_path = os.path.join('sample_data', 'papers.json')
    stats_path = os.path.join('sample_data', 'corpus_analysis.json')
    
    try:
        if os.path.exists(papers_path):
            with open(papers_path, 'r', encoding='utf-8') as f:
                papers_data = json.load(f)
            print(f"Successfully loaded {len(papers_data)} papers.")
        else:
            print(f"Warning: {papers_path} not found.")
            
        if os.path.exists(stats_path):
            with open(stats_path, 'r', encoding='utf-8') as f:
                corpus_analysis_data = json.load(f)
            print("Successfully loaded corpus analysis.")
        else:
            print(f"Warning: {stats_path} not found.")
            
    except Exception as e:
        print(f"Error loading data: {e}")

class ArXivRequestHandler(http.server.BaseHTTPRequestHandler):
    
    def log_custom(self, status_code, message, detail):
        timestamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        print(f"[{timestamp}] {self.command} {self.path} - {status_code} {message} {detail}")

    def log_message(self, format, *args):
        pass

    def send_json_response(self, status_code, data, message="OK", detail=""):
        try:
            response_body = json.dumps(data, ensure_ascii=False).encode('utf-8')
            self.send_response(status_code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(response_body)))
            self.end_headers()
            self.wfile.write(response_body)
            self.log_custom(status_code, message, detail)
        except Exception as e:
            self.send_error_json(500, "Internal Server Error", str(e))

    def send_error_json(self, status_code, message, detail=""):
        error_data = {"error": message}
        if detail:
            error_data["detail"] = detail
            
        response_body = json.dumps(error_data, ensure_ascii=False).encode('utf-8')
        self.send_response(status_code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)
        
        log_detail = f"({message})"
        self.log_custom(status_code, self.responses.get(status_code, [message])[0], log_detail)

    def do_GET(self):
        try:
            parsed_path = urllib.parse.urlparse(self.path)
            path = parsed_path.path
            
            if path == '/papers':
                self.handle_get_all_papers()
                
            elif path == '/search':
                query_params = urllib.parse.parse_qs(parsed_path.query)
                self.handle_search(query_params)
                
            elif path == '/stats':
                self.handle_get_stats()
                
            elif re.match(r'^/papers/([^/]+)$', path):
                match = re.match(r'^/papers/([^/]+)$', path)
                arxiv_id = match.group(1)
                self.handle_get_single_paper(arxiv_id)
                
            else:
                self.send_error_json(404, "Not Found", "Endpoint does not exist")
                
        except Exception as e:
            traceback.print_exc()
            self.send_error_json(500, "Internal Server Error", str(e))

    def handle_get_all_papers(self):
        results = []
        for p in papers_data:
            results.append({
                "arxiv_id": p.get("arxiv_id"),
                "title": p.get("title"),
                "authors": p.get("authors", []),
                "categories": p.get("categories", [])
            })
        self.send_json_response(200, results, "OK", f"({len(results)} results)")

    def handle_get_single_paper(self, arxiv_id):
        for p in papers_data:
            if p.get("arxiv_id") == arxiv_id:
                self.send_json_response(200, p, "OK", f"({arxiv_id})")
                return
        
        self.send_error_json(404, "Paper Not Found", f"arxiv_id {arxiv_id} not found in database")

    def handle_search(self, query_params):
        if 'q' not in query_params or not query_params['q'][0].strip():
            self.send_error_json(400, "Bad Request", "Missing or empty search query parameter 'q'")
            return
            
        query_string = query_params['q'][0].strip()
        query_terms = [term.lower() for term in query_string.split()]
        
        results = []
        
        for p in papers_data:
            title_lower = p.get('title', '').lower()
            abstract_lower = p.get('abstract', '').lower()
            
            all_terms_present = True
            for term in query_terms:
                if term not in title_lower and term not in abstract_lower:
                    all_terms_present = False
                    break
                    
            if not all_terms_present:
                continue
                
            score = 0
            matches_in = set()
            
            for term in query_terms:
                t_count = title_lower.count(term)
                a_count = abstract_lower.count(term)
                
                if t_count > 0:
                    matches_in.add("title")
                    score += t_count
                if a_count > 0:
                    matches_in.add("abstract")
                    score += a_count
                    
            results.append({
                "arxiv_id": p.get("arxiv_id"),
                "title": p.get("title"),
                "match_score": score,
                "matches_in": list(matches_in)
            })
            
        results.sort(key=lambda x: x['match_score'], reverse=True)
        
        response_data = {
            "query": query_string,
            "results": results
        }
        self.send_json_response(200, response_data, "OK", f"({len(results)} matches)")

    def handle_get_stats(self):
        if not corpus_analysis_data:
            self.send_error_json(500, "Internal Server Error", "Corpus analysis data is not available")
            return
            
        corpus_stats = corpus_analysis_data.get("corpus_stats", {})
        top_50 = corpus_analysis_data.get("top_50_words", [])
        
        stats_response = {
            "total_papers": corpus_stats.get("total_abstracts", len(papers_data)),
            "total_words": corpus_stats.get("total_words", 0),
            "unique_words": corpus_stats.get("unique_words_global", 0),
            "top_10_words": [{"word": w.get("word"), "frequency": w.get("frequency")} for w in top_50[:10]],
            "category_distribution": corpus_analysis_data.get("category_distribution", {})
        }
        
        self.send_json_response(200, stats_response, "OK", "(statistics generated)")


def run_server(port):
    server_address = ('0.0.0.0', port)
    
    try:
        from http.server import ThreadingHTTPServer
        httpd = ThreadingHTTPServer(server_address, ArXivRequestHandler)
    except ImportError:
        httpd = http.server.HTTPServer(server_address, ArXivRequestHandler)
        
    print(f"Server is starting on port {port}...")
    print("Press Ctrl+C to stop.")
    
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("Server stopped.")

if __name__ == '__main__':
    port = 8080
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            print(f"Invalid port number: {sys.argv[1]}. Using default 8080.")
            
    load_data()
    run_server(port)