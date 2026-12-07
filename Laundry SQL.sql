create schema Laundry ;

use Laundry ;
create table Customer (
Customer_ID VARCHAR(10) PRIMARY KEY,
Name VARCHAR(100) NOT NULL,
Phone VARCHAR(10) NOT NULL,
House_Number VARCHAR(20),
Point_Balance INT default 0
);

create table Service_Type ( 
Service_ID VARCHAR(10) PRIMARY KEY,
Service_name VARCHAR(50) NOT NULL,
Unit VARCHAR(20) NOT NULL,
Price_Per_Unit DECIMAL(10,2) NOT NULL
);

create table Status_Order (
Status_ID VARCHAR(10) PRIMARY KEY,
Status_Name VARCHAR(50) NOT NULL
);

create table Laundry_Order (
Order_ID VARCHAR(15)  PRIMARY KEY,
Dropoff_Time DATETIME NOT NULL,
Due_Time DATETIME NOT NULL,
Customer_ID VARCHAR(10) NOT NULL,
foreign key (Customer_ID) references Customer(Customer_ID)
on update cascade on delete restrict
);

create table Order_Detail (
Detail_ID INT NOT NULL,
Order_ID VARCHAR(15) NOT NULL,
Service_ID VARCHAR(10) NOT NULL,
Quantity DECIMAL(10,2) NOT NULL,
Sub_Total DECIMAL(10,2) NOT NULL,
PRIMARY KEY (Detail_ID, Order_ID),
foreign key (Order_ID)  references Laundry_Order(Order_ID)
on update cascade on delete restrict,
foreign key (Service_ID)  references Service_Type(Service_ID)
on update cascade on delete restrict
);

CREATE TABLE Status (
Track_ID INT NOT NULL,
Order_ID VARCHAR(15) NOT NULL,
Status_ID VARCHAR(10) NOT NULL,
PRIMARY KEY (Track_ID, Order_ID),
foreign key (Order_ID) references Laundry_Order(Order_ID)
on update cascade on delete restrict,
foreign key (Status_ID) references Status_Order(Status_ID)
on update cascade on delete restrict
);

CREATE TABLE Payment (
Payment_ID VARCHAR(15) PRIMARY KEY,
Order_ID VARCHAR(15) NOT NULL UNIQUE,
Total_Price DECIMAL(10,2) NOT NULL,
Discount_Amount DECIMAL(10,2) DEFAULT 0,
Earned_Points INT DEFAULT 0,
Points_Used INT DEFAULT 0,
foreign key (Order_ID) references Laundry_Order(Order_ID)
on update cascade on delete restrict
);

alter table order_detail drop primary key ;
alter table order_detail modify Detail_ID INT NOT NULL auto_increment primary key ;

alter table status drop primary key ;
alter table status modify Track_ID INT NOT NULL auto_increment primary key ;

INSERT INTO Status_Order (Status_ID, Status_Name) 
VALUES
('ST01', 'รับฝากผ้า'),
('ST02', 'รอดำเนินการ'),
('ST03', 'กำลังดำเนินการ'),
('ST04', 'เสร็จเรียบร้อย/รอรับกลับ'),
('ST05', 'ลูกค้ารับผ้าคืนแล้ว'),
('ST06', 'ยกเลิก');

INSERT INTO Service_Type (Service_ID, Service_Name, Unit, Price_Per_Unit) 
VALUES
('S01', 'ซักอบรีด', 'ชิ้น', 15.00),
('S02', 'ซักแห้ง', 'ชิ้น', 60.00),
('S03', 'ซักผ้านวม', 'ผืน', 120.00),
('S04', 'รีดอย่างเดียว', 'ชิ้น', 10.00),
('S05', 'ซักพับเหมาตระกร้า', 'กิโลกรัม', 40.00),
('S06', 'ซักผ้า', 'กิโลกรัม', 30.00),
('S07', 'อบผ้า', 'กิโลกรัม', 20.00);


SELECT Phone, COUNT(*) AS n, GROUP_CONCAT(Customer_ID) AS ids
FROM Customer GROUP BY Phone HAVING n > 1;

ALTER TABLE Customer ADD UNIQUE KEY uq_customer_phone (Phone);

SHOW COLUMNS FROM Status LIKE 'Updated_At';

ALTER TABLE Status ADD COLUMN Updated_At DATETIME DEFAULT CURRENT_TIMESTAMP;

UPDATE Status s
JOIN Laundry_Order lo ON s.Order_ID = lo.Order_ID
SET s.Updated_At = lo.Dropoff_Time
WHERE s.Track_ID > 0;

ALTER TABLE Status ADD COLUMN Note VARCHAR(255) NULL;

ALTER TABLE Payment ADD COLUMN Paid_At DATETIME NULL;

-- ข้อมูลเก่าไม่เคยบันทึกวันที่ชำระ ใช้วันที่รับผ้าแทนเป็นค่าประมาณ
UPDATE Payment p
JOIN Laundry_Order lo ON p.Order_ID = lo.Order_ID
SET p.Paid_At = lo.Dropoff_Time
WHERE p.Payment_ID > '';

-- Check Data
SELECT * FROM Customer;
select * from Service_Type ;
select * from laundry_order ;
select * from status ;