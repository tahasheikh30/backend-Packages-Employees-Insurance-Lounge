-- A travel request also takes the passport.
ALTER TABLE application_documents DROP CONSTRAINT application_documents_kind_check;
ALTER TABLE application_documents ADD CONSTRAINT application_documents_kind_check CHECK (kind IN ('delivery_order','registration_certificate',
    'cnic_front','cnic_back','passport','picture_1','picture_2','picture_3','picture_4','picture_5','picture_6','picture_7','picture_8'));
