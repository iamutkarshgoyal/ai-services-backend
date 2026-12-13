-- Optional fictional fixtures, after provisioning employee sam in tenant demo.
INSERT INTO assistant.room(tenant,name) VALUES ('demo','Birch') ON CONFLICT DO NOTHING;
INSERT INTO assistant.invoice(tenant,invoice_id,owner_id,status,total_amount)
VALUES ('demo','INV-1001','sam','Pending',3000.00) ON CONFLICT DO NOTHING;
