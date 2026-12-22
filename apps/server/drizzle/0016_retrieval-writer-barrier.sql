CREATE TABLE `retrieval_cache_writers` (
	`generation_id` text PRIMARY KEY NOT NULL,
	`token` text NOT NULL,
	FOREIGN KEY (`generation_id`) REFERENCES `retrieval_cache_generations`(`id`) ON UPDATE no action ON DELETE no action
);
