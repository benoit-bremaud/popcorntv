CREATE TABLE `retrieval_cache_eviction` (
	`id` integer PRIMARY KEY NOT NULL,
	`token` text NOT NULL,
	`generation_id` text NOT NULL,
	`reason` text NOT NULL,
	FOREIGN KEY (`generation_id`) REFERENCES `retrieval_cache_generations`(`id`) ON UPDATE no action ON DELETE no action,
	CONSTRAINT "retrieval_cache_eviction_singleton" CHECK("retrieval_cache_eviction"."id" = 1),
	CONSTRAINT "retrieval_cache_eviction_reason" CHECK("retrieval_cache_eviction"."reason" IN ('unplayed_prefetch', 'idle_playback'))
);
