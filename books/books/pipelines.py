import pymongo
import logging
import hashlib
from urllib.parse import urlparse, urlunparse

from scrapy.exceptions import DropItem
from itemadapter import ItemAdapter

class MongoPipeline:
    COLLECTION_NAME = "books"

    def __init__(self, mongo_uri, mongo_db):
        self.mongo_uri = mongo_uri
        self.mongo_db = mongo_db
        self.logger = logging.getLogger(__name__)

    @classmethod
    def from_crawler(cls, crawler):
        return cls(
            mongo_uri=crawler.settings.get("MONGO_URI"),
            mongo_db=crawler.settings.get("MONGO_DATABASE"),
        )

    def open_spider(self, spider):
        self.client = pymongo.MongoClient(self.mongo_uri)
        self.db = self.client[self.mongo_db]
        self.logger.info(f"Connected to MongoDB: {self.mongo_uri}/{self.mongo_db}")
        # Ensure an index on _id exists (it always does) and optional unique index on url
        try:
            self.db[self.COLLECTION_NAME].create_index("url", unique=True)
        except Exception:
            pass

    def close_spider(self, spider):
        self.client.close()
        self.logger.info("MongoDB connection closed")

    def process_item(self, item, spider):
        adapter = ItemAdapter(item)
        normalized_url = self.normalize_url(adapter.get("url"))
        adapter["url"] = normalized_url
        item_id = self.compute_item_id(normalized_url)
        adapter["_id"] = item_id
        try:
            # Use upsert to avoid race and ensure single document per _id
            self.db[self.COLLECTION_NAME].update_one(
                {"_id": item_id}, {"$setOnInsert": adapter.asdict()}, upsert=True
            )
            return adapter.item
        except pymongo.errors.DuplicateKeyError:
            raise DropItem(f"Duplicate item found: {normalized_url}")

    def compute_item_id(self, url):
        return hashlib.sha256((url or "").encode("utf-8")).hexdigest()

    def normalize_url(self, url):
        if not url:
            return url
        parsed = urlparse(url)
        # Drop fragment and normalize scheme/host lowercase
        parsed = parsed._replace(
            scheme=parsed.scheme.lower(),
            netloc=parsed.netloc.lower(),
            fragment="",
        )
        # Remove default port if present and normalize path without trailing slash differences
        path = parsed.path or "/"
        # Remove multiple slashes
        while "//" in path:
            path = path.replace("//", "/")
        parsed = parsed._replace(path=path)
        return urlunparse(parsed)