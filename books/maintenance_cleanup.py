import argparse
import sys
from typing import Dict, List, Tuple
from urllib.parse import urlparse, urlunparse

import pymongo

DB_NAME = "books_db"
COLLECTION = "books"


def normalize_url(url: str) -> str:
	if not url:
		return url
	p = urlparse(url)
	p = p._replace(scheme=p.scheme.lower(), netloc=p.netloc.lower(), fragment="")
	path = p.path or "/"
	while "//" in path:
		path = path.replace("//", "/")
	p = p._replace(path=path)
	return urlunparse(p)


def find_duplicates(col) -> Tuple[int, Dict[str, List[dict]]]:
	by_norm: Dict[str, List[dict]] = {}
	for doc in col.find({}, {"_id": 1, "url": 1, "title": 1, "price": 1}):
		norm = normalize_url(doc.get("url"))
		by_norm.setdefault(norm, []).append(doc)
	dups = {k: v for k, v in by_norm.items() if len(v) > 1}
	return sum(len(v) - 1 for v in dups.values()), dups


def remove_duplicates(col, duplicates: Dict[str, List[dict]], dry_run: bool) -> Tuple[int, int]:
	removed = 0
	updated = 0
	for norm, docs in duplicates.items():
		# Keep deterministic: smallest _id string representation
		docs_sorted = sorted(docs, key=lambda d: str(d["_id"]))
		keep = docs_sorted[0]
		to_delete = [d for d in docs_sorted[1:]]
		# Ensure kept doc has normalized URL
		if keep.get("url") != norm:
			updated += 1
			if not dry_run:
				col.update_one({"_id": keep["_id"]}, {"$set": {"url": norm}})
		# Remove others
		if not dry_run and to_delete:
			col.delete_many({"_id": {"$in": [d["_id"] for d in to_delete]}})
		removed += len(to_delete)
	return removed, updated


def ensure_unique_index(col, dry_run: bool) -> None:
	# Create unique index on url; background is deprecated on 4.4+, server handles building
	if not dry_run:
		try:
			col.create_index("url", unique=True)
		except pymongo.errors.OperationFailure as e:
			# Already exists or conflicting data; best effort
			print(f"Index creation warning: {e}")


def main() -> int:
	parser = argparse.ArgumentParser(description="Normalize URLs and remove duplicates by normalized URL")
	parser.add_argument("--mongo-uri", default="mongodb://localhost:27017", help="MongoDB URI")
	parser.add_argument("--db", default=DB_NAME, help="Database name")
	parser.add_argument("--collection", default=COLLECTION, help="Collection name")
	parser.add_argument("--dry-run", action="store_true", help="Only report, do not modify")
	args = parser.parse_args()

	client = pymongo.MongoClient(args.mongo_uri)
	db = client[args.db]
	col = db[args.collection]

	total_before = col.count_documents({})
	dup_count, dups = find_duplicates(col)
	print(f"Documents before: {total_before}")
	print(f"Duplicate docs detected (to remove): {dup_count}")
	print(f"Duplicate groups: {len(dups)}")

	removed = 0
	updated = 0
	if dups:
		removed, updated = remove_duplicates(col, dups, args.dry_run)

	# Also normalize all remaining URLs to canonical form
	if not args.dry_run:
		bulk = []
		for doc in col.find({}, {"_id": 1, "url": 1}):
			norm = normalize_url(doc.get("url"))
			if norm != doc.get("url"):
				bulk.append(pymongo.UpdateOne({"_id": doc["_id"]}, {"$set": {"url": norm}}))
				if len(bulk) >= 1000:
					col.bulk_write(bulk)
					bulk = []
		if bulk:
			col.bulk_write(bulk)

	ensure_unique_index(col, args.dry_run)

	total_after = col.count_documents({})
	print(f"Documents after: {total_after}")
	print(f"Removed: {removed}, URLs updated: {updated}")
	return 0


if __name__ == "__main__":
	sys.exit(main())
