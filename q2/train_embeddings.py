import sys
import os
import json
import re
import argparse
from datetime import datetime, timezone
from collections import Counter

import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader

VOCAB_SIZE = 3000
HIDDEN_DIM = 256
EMBEDDING_DIM = 64

def clean_text(text):
    if not text:
        return []
    text = text.lower()
    text = re.sub(r'[^a-z\s]', ' ', text)
    words = text.split()
    words = [w for w in words if len(w) >= 2]
    return words

def build_vocabulary(papers, vocab_size):
    all_words = []
    for p in papers:
        all_words.extend(clean_text(p.get('abstract', '')))
    
    total_words_count = len(all_words)
    counter = Counter(all_words)
    
    most_common = counter.most_common(vocab_size - 1)
    
    vocab_to_idx = {'<UNK>': 0}
    idx_to_vocab = {'0': '<UNK>'}
    
    for idx, (word, _) in enumerate(most_common, start=1):
        vocab_to_idx[word] = idx
        idx_to_vocab[str(idx)] = word
        
    return vocab_to_idx, idx_to_vocab, total_words_count

class ArxivBoWDataset(Dataset):
    def __init__(self, papers, vocab_to_idx, vocab_size):
        self.papers = [p for p in papers if 'arxiv_id' in p and 'abstract' in p]
        self.vocab_to_idx = vocab_to_idx
        self.vocab_size = vocab_size

    def __len__(self):
        return len(self.papers)

    def __getitem__(self, idx):
        paper = self.papers[idx]
        arxiv_id = paper['arxiv_id']
        words = clean_text(paper['abstract'])
        
        bow = torch.zeros(self.vocab_size, dtype=torch.float32)
        for w in words:
            word_idx = self.vocab_to_idx.get(w, 0)
            bow[word_idx] = 1.0
            
        return arxiv_id, bow

class TextAutoencoder(nn.Module):
    def __init__(self, vocab_size, hidden_dim, embedding_dim):
        super().__init__()
        # Encoder: vocab_size → hidden_dim → embedding_dim
        self.encoder = nn.Sequential(
            nn.Linear(vocab_size, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, embedding_dim)
        )

        # Decoder: embedding_dim → hidden_dim → vocab_size
        self.decoder = nn.Sequential(
            nn.Linear(embedding_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, vocab_size),
            nn.Sigmoid()  # Output probabilities
        )

    def forward(self, x):
        # Encode to bottleneck
        embedding = self.encoder(x)
        # Decode back to vocabulary space
        reconstruction = self.decoder(embedding)
        return reconstruction, embedding

def main():
    parser = argparse.ArgumentParser(description="Train text autoencoder")
    parser.add_argument("input_papers", help="Path to input papers.json")
    parser.add_argument("output_dir", help="Path to output directory")
    parser.add_argument("--epochs", type=int, default=50, help="Number of training epochs")
    parser.add_argument("--batch_size", type=int, default=32, help="Batch size")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    start_time = datetime.now(timezone.utc)

    print(f"Loading abstracts from {args.input_papers}...")
    try:
        with open(args.input_papers, 'r', encoding='utf-8') as f:
            papers = json.load(f)
    except Exception as e:
        print(f"Error reading input file: {e}")
        sys.exit(1)
        
    print(f"Found {len(papers)} abstracts")

    print("Building vocabulary...")
    vocab_to_idx, idx_to_vocab, total_words = build_vocabulary(papers, VOCAB_SIZE)
    print(f"Vocabulary size: {len(vocab_to_idx)} words")

    dataset = ArxivBoWDataset(papers, vocab_to_idx, VOCAB_SIZE)
    dataloader = DataLoader(dataset, batch_size=args.batch_size, shuffle=True)
    inference_loader = DataLoader(dataset, batch_size=args.batch_size, shuffle=False)

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    model = TextAutoencoder(VOCAB_SIZE, HIDDEN_DIM, EMBEDDING_DIM).to(device)
    
    total_params = sum(p.numel() for p in model.parameters())
    print(f"Model architecture: {VOCAB_SIZE} -> {HIDDEN_DIM} -> {EMBEDDING_DIM} -> {HIDDEN_DIM} -> {VOCAB_SIZE}")
    print(f"Total parameters: {total_params:,} (under 2,000,000 limit)")
    
    if total_params > 2000000:
        print("ERROR: Parameter count exceeds 2,000,000 limit!")
        sys.exit(1)

    criterion = nn.BCELoss()
    optimizer = optim.Adam(model.parameters(), lr=0.001)

    print("\nTraining autoencoder...")
    model.train()
    final_loss = 0.0
    
    for epoch in range(1, args.epochs + 1):
        epoch_loss = 0.0
        for _, bow in dataloader:
            bow = bow.to(device)
            optimizer.zero_grad()
            
            reconstruction, _ = model(bow)
            loss = criterion(reconstruction, bow)
            
            loss.backward()
            optimizer.step()
            
            epoch_loss += loss.item() * bow.size(0)
            
        epoch_loss /= len(dataset)
        final_loss = epoch_loss
        
        if epoch % 10 == 0 or epoch == args.epochs:
            print(f"Epoch {epoch}/{args.epochs}, Loss: {epoch_loss:.4f}")

    end_time = datetime.now(timezone.utc)
    duration = (end_time - start_time).total_seconds()
    print(f"Training complete in {duration:.1f} seconds")

    print("Generating embeddings...")
    model.eval()
    embeddings_list = []
    inference_criterion = nn.BCELoss(reduction='none') 
    
    with torch.no_grad():
        for arxiv_ids, bows in inference_loader:
            bows = bows.to(device)
            reconstructions, embeddings = model(bows)
            
            losses = inference_criterion(reconstructions, bows).mean(dim=1)
            
            for i in range(len(arxiv_ids)):
                embeddings_list.append({
                    "arxiv_id": arxiv_ids[i],
                    "embedding": [round(x, 4) for x in embeddings[i].cpu().tolist()],
                    "reconstruction_loss": float(losses[i].cpu().item())
                })

    out_dir = args.output_dir
    
    # File 1: model.pth
    torch.save({
        'model_state_dict': model.state_dict(),
        'vocab_to_idx': vocab_to_idx,
        'model_config': {
            'vocab_size': VOCAB_SIZE,
            'hidden_dim': HIDDEN_DIM,
            'embedding_dim': EMBEDDING_DIM
        }
    }, os.path.join(out_dir, 'model.pth'))
    
    # File 2: embeddings.json
    with open(os.path.join(out_dir, 'embeddings.json'), 'w') as f:
        json.dump(embeddings_list, f, indent=2)
        
    # File 3: vocabulary.json
    with open(os.path.join(out_dir, 'vocabulary.json'), 'w') as f:
        json.dump({
            "vocab_to_idx": vocab_to_idx,
            "idx_to_vocab": idx_to_vocab,
            "vocab_size": len(vocab_to_idx),
            "total_words": total_words
        }, f, indent=2)
        
    # File 4: training_log.json
    with open(os.path.join(out_dir, 'training_log.json'), 'w') as f:
        json.dump({
            "start_time": start_time.strftime('%Y-%m-%dT%H:%M:%SZ'),
            "end_time": end_time.strftime('%Y-%m-%dT%H:%M:%SZ'),
            "epochs": args.epochs,
            "final_loss": final_loss,
            "total_parameters": total_params,
            "papers_processed": len(dataset),
            "embedding_dimension": EMBEDDING_DIM
        }, f, indent=2)
        
    print("All files saved successfully.")

if __name__ == "__main__":
    main()